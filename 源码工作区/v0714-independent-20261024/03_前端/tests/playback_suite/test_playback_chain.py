import base64,http.client,json,urllib.parse
from pathlib import Path
import pytest
from desktop.playback_controller import PlaybackController
from workflows import task_config_generate,import_md,learning_timer

@pytest.fixture
def player(tmp_path):
    md=tmp_path/'lesson.md'
    block={'schema':'STUDYCHECK_EVAL_V1','task_id':'T001','watch_required_seconds':100,'video_duration_seconds':100,'total':30,'questions':[{'id':f'Q{i}','kind':f'题{i}','no':i,'question':f'测试问题{i}','points':10,'reference_answer':'测试答案','rubric':[]} for i in range(1,4)]}
    encoded=base64.urlsafe_b64encode(json.dumps(block,ensure_ascii=False).encode()).decode().rstrip('=')
    md.write_text('# 隔离测试课程\n\n## 逐集任务\n\n### Day01｜第 1 天\n\n- P001 测试视频｜00:01:40｜https://www.bilibili.com/video/BV1tDsgzxECr/?p=1\n  - 题目：（1）测试问题1 （2）测试问题2 （3）测试问题3\n<!--STUDYCHECK_EVAL_V1:'+encoded+'-->\n',encoding='utf-8')
    config=task_config_generate.generate_local_config(md)
    assert config and config['homework_fields']
    task_config_generate.write_task_config(md,config)
    course=import_md.initialize_course_from_cache(md)
    assert course is not None
    items=course['items']
    item=list(items.values())[0] if isinstance(items,dict) else items[0]
    media=tmp_path/'video.mp4'; data=bytes(range(256))*4096;media.write_bytes(data)
    controller=PlaybackController(sessions_path=tmp_path/'sessions.json',log_callback=lambda _:None,run_on_ui=lambda f,*a:f(*a),refresh_learning_list=lambda:None)
    url=controller.open_player(md,item,media,open_browser=False)
    parsed=urllib.parse.urlparse(url)
    token=urllib.parse.parse_qs(parsed.query)['token'][0]
    record=controller.sessions.record_for_token(token)
    def connect():return http.client.HTTPConnection(parsed.hostname,parsed.port,timeout=10)
    def request(method,path,payload=None,headers=None,conn=None):
        conn=conn or connect()
        body=json.dumps(payload).encode() if payload is not None else None
        conn.request(method,path+'?token='+token,body=body,headers=headers or ({'Content-Type':'application/json'} if body else {}))
        r=conn.getresponse();result=(r.status,dict(r.getheaders()),r.read());return result
    yield controller,record,item,config,request,connect,data
    controller.shutdown_server()

def test_import_play_watch_save_and_range(player):
    c,record,item,config,req,connect,data=player
    status,_,body=req('GET','/player');assert status==200 and '作业填写区' in body.decode()
    status,headers,body=req('GET','/video',headers={'Range':'bytes=100-999'})
    assert status==206 and body==data[100:1000] and headers['Content-Range']==f'bytes 100-999/{len(data)}'
    payload={'event':'progress','session_id':'normal','duration_seconds':100,'watched_seconds':20,'position_seconds':20}
    status,_,body=req('POST','/progress',payload);assert status==200 and json.loads(body)['ok']
    taskdir=Path(item['task_dir']);log=json.loads((taskdir/'watch_log.json').read_text(encoding='utf-8-sig'))
    assert log['events'][-1]['watched_seconds']==20
    answers={f['key']:'隔离测试答案 '+f['key'] for f in config['homework_fields']}
    status,_,body=req('POST','/homework-save',answers);assert status==200,body
    saved=json.loads(body);assert saved['ok']
    stored=json.loads(Path(saved['saved_homework_files']['json']).read_text(encoding='utf-8-sig'))
    assert stored['answers'] and all(stored['answers'].values())
    status,_,body=req('GET','/video',headers={'Range':'bytes=-256'});assert status==206 and body==data[-256:]
    status,_,_=req('GET','/video',headers={'Range':'bytes=99999999-'});assert status==416

def test_progress_failure_returns_json_and_media_continues(player):
    c,record,item,config,req,connect,data=player
    c.shutdown_server()
    def fail(*args):raise OSError('isolated simulated disk failure')
    c.record_progress=fail
    c.ensure_server()
    # Restart may select a different port: use actual server address and token.
    token=next(iter(c.tokens))
    conn=http.client.HTTPConnection(*c.server.server_address,timeout=10)
    try:
        conn.request('POST','/progress?token='+token,body=b'{}',headers={'Content-Type':'application/json'})
        r=conn.getresponse();body=r.read();assert r.status==500
        result=json.loads(body);assert result['ok'] is False and '保存失败' in result['error']
        conn.request('GET','/video?token='+token,headers={'Range':'bytes=0-255'})
        r=conn.getresponse();assert r.status==206 and r.read()==data[:256]
    finally:conn.close()

@pytest.mark.parametrize('online,expected',[(False,0),(True,90)])
def test_local_stall_cannot_gain_wallclock_credit(player,monkeypatch,online,expected):
    c,record,item,config,req,connect,data=player
    monkeypatch.setattr(learning_timer,'on_learning_event',lambda *a,**k:{'ok':True,'effective_seconds':90,'eligible':False})
    record.update(student_id='isolated',assignment_key='isolated',online_mode=online,declared_video_duration_seconds=100,watch_duration_seconds=100,required_seconds=100)
    result=c.record_progress(record,{'event':'progress','session_id':'stall','duration_seconds':100,'watched_seconds':0,'position_seconds':0,'degraded_playback':True})
    assert result['ok']
    log=json.loads((Path(item['task_dir'])/'watch_log.json').read_text(encoding='utf-8-sig'))
    assert log['events'][-1]['watched_seconds']==expected
@pytest.mark.parametrize('stored_mode,expected',[(False,0),('False',0),('false',0),(True,90),('True',90)])
def test_restored_session_preserves_playback_mode(player,monkeypatch,stored_mode,expected):
    c,record,item,config,req,connect,data=player
    monkeypatch.setattr(learning_timer,'on_learning_event',lambda *a,**k:{'ok':True,'effective_seconds':90,'eligible':False})
    record.update(student_id='isolated',assignment_key='isolated',online_mode=stored_mode,required_seconds=100)
    token=next(iter(c.tokens));c.sessions.write_sessions();c.tokens.clear()
    restored=c.sessions.record_for_token(token)
    assert isinstance(restored['online_mode'],bool)
    result=c.record_progress(restored,{'event':'progress','session_id':'restored','duration_seconds':100,'watched_seconds':0,'position_seconds':0,'degraded_playback':True})
    assert result['ok']

def test_player_render_failure_returns_error_page_not_empty_response(player):
    """播放页渲染抛异常必须返回可见 HTML 错误页。

    回归 2026-11-19 用户截图「127.0.0.1 未发送任何数据」：这是浏览器
    ERR_EMPTY_RESPONSE——HTTP 连接建立后服务端未写任何字节就断开。
    若 render_player 回调异常未被 handler 捕获，BaseHTTPRequestHandler
    会直接关连接，正好产生该症状。修复后应返回 500 + 可复制诊断。
    """
    c,record,item,config,req,connect,data=player
    c.shutdown_server()
    def fail(*args,**kwargs):raise OSError('isolated simulated render failure')
    c.render_player_page=fail
    c.ensure_server()
    token=next(iter(c.tokens))
    conn=http.client.HTTPConnection(*c.server.server_address,timeout=10)
    try:
        conn.request('GET','/player?token='+token)
        r=conn.getresponse();body=r.read()
        assert r.status==500, f"期望 500 错误页，实际 {r.status}: {body[:200]!r}"
        assert body and ('播放页' in body.decode('utf-8','replace')), body[:200]
    except (http.client.BadStatusLine, ConnectionResetError) as exc:
        pytest.fail(f"播放页渲染失败导致空响应（截图症状）: {exc!r}")
    finally:
        conn.close()


def test_unbound_activate_resubmit_returns_404_not_500(tmp_path):
    """没绑定补时回调时必须是 404「当前版本不可用」，不能 500 伪装成服务故障。

    9.21 的教训：以前靠 `callbacks.activate_resubmit = ...` 动态挂属性，漏绑定就
    AttributeError → 500，前端只能显示"稍后重试"，排查时看不出是没接线。
    """
    import http.client as http_client
    from services import playback_http_service as svc

    record = {"session_id": "s-unbound", "video_path": str(tmp_path / "v.mp4")}

    def _raise(*_a, **_k):
        raise AssertionError("这条路由在未绑定时不该调用任何回调")

    callbacks = svc.PlaybackCallbacks(
        record_for_token=lambda token: record if token == "t-unbound" else None,
        expired_message=lambda: "已过期",
        render_player=_raise,
        refresh_learning_list=lambda: None,
        log=lambda _m: None,
        save_homework=_raise,
        upload_attachment=_raise,
        delete_attachment=_raise,
        record_progress=_raise,
        complete_video=_raise,
        request_resubmit=_raise,
        resubmit_status=_raise,
    )
    server, thread, _url = svc.start_server(callbacks)
    try:
        conn = http_client.HTTPConnection(*server.server_address, timeout=10)
        conn.request("POST", "/resubmit-activate?token=t-unbound", body=b"{}",
                     headers={"Content-Type": "application/json"})
        response = conn.getresponse()
        payload = json.loads(response.read())
        assert response.status == 404, response.status
        assert payload["ok"] is False and payload["error_code"] == "RESUBMIT_UNAVAILABLE"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
