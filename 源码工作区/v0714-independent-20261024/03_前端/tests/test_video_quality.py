"""本地 HTTP 视频源 + 真实 yt-dlp：验证最终文件，不请求真实平台。"""
import functools
import hashlib
import http.server
import subprocess
import threading
from pathlib import Path
import pytest
import imageio_ffmpeg
import yt_dlp
from yt_dlp.extractor.common import InfoExtractor
from services import video_service, douyin_browser_download


@pytest.fixture(scope="module")
def media_source(tmp_path_factory):
    root=tmp_path_factory.mktemp("video-source")
    ffmpeg=imageio_ffmpeg.get_ffmpeg_exe()
    for height in (360,1080):
        width=height*16//9
        completed=subprocess.run([ffmpeg,"-hide_banner","-loglevel","error","-f","lavfi","-i",
            f"testsrc2=size={width}x{height}:rate=10","-f","lavfi","-i","sine=frequency=440:sample_rate=44100",
            "-t","2","-c:v","libx264","-preset","ultrafast","-crf","20","-pix_fmt","yuv420p",
            "-c:a","aac","-shortest","-y",str(root/f"{height}.mp4")],capture_output=True,timeout=40)
        assert completed.returncode==0,completed.stderr.decode(errors="replace")
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self,*args): pass
    server=http.server.ThreadingHTTPServer(("127.0.0.1",0),functools.partial(Quiet,directory=str(root)))
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    yield root,f"http://127.0.0.1:{server.server_port}"
    server.shutdown(); server.server_close(); thread.join(timeout=5)


@pytest.mark.parametrize("heights",[(360,1080),(360,)])
def test_download_preserves_highest_available_file(media_source,tmp_path,monkeypatch,heights):
    root,base_url=media_source
    selected_options=[]
    original=yt_dlp.YoutubeDL
    class FixtureIE(InfoExtractor):
        _VALID_URL=r"https://www[.]bilibili[.]com/video/(?P<id>BVTEST)"
        def _real_extract(self,url):
            return {"id":"quality-test","title":"课程文字画质测试","duration":2,
                "formats":[{"format_id":str(h),"url":f"{base_url}/{h}.mp4","ext":"mp4",
                    "width":h*16//9,"height":h,"vcodec":"avc1.42E01E","acodec":"mp4a.40.2",
                    "tbr":h*2} for h in heights]}
    def real_downloader(options):
        selected_options.append(options)
        downloader=original(options,auto_init=False)
        downloader.add_info_extractor(FixtureIE())
        return downloader
    monkeypatch.setattr(yt_dlp,"YoutubeDL",real_downloader)
    monkeypatch.setattr(video_service,"CURRENT_DOWNLOADS_DIR",tmp_path/"downloads")
    monkeypatch.setattr(douyin_browser_download,"probe_video",lambda path:{"ok":True,"duration":2,"has_audio":True,"width":max(heights)*16//9,"height":max(heights)})
    md=tmp_path/"lesson.md"; md.write_text("# 课程\n",encoding="utf-8")
    url="https://www.bilibili.com/video/BVTEST"
    result=video_service.download_learning_videos(md,course={"items":{}},
        markdown_video_items=[{"url":url,"day_key":"day01","title":"测试课程"}],day_key="day01",max_workers=1)
    assert result["ok"],result
    row=result["results"][0]
    saved=Path(row["files"][0])
    source=root/f"{max(heights)}.mp4"
    assert hashlib.sha256(saved.read_bytes()).digest()==hashlib.sha256(source.read_bytes()).digest()
    assert row["download_selection"]["height"]==max(heights)
    assert "height<=" not in selected_options[0]["format"]
    assert not selected_options[0].get("postprocessors")


def test_douyin_prefers_high_resolution_variant_over_preview():
    item={"video":{"play_addr":{"url_list":["https://x.douyinvod.com/preview.mp4"],"width":640,"height":360},
        "bit_rate":[
            {"bit_rate":"500000","play_addr":{"width":1280,"height":720,"url_list":["https://x.douyinvod.com/720.mp4"]}},
            {"bit_rate":"1000000","play_addr":{"width":1920,"height":1080,"url_list":["https://x.douyinvod.com/1080.mp4"]}},
        ]}}
    urls=douyin_browser_download._candidate_urls(item)
    assert urls[0].endswith("1080.mp4")
    assert urls[-1].endswith("preview.mp4")


def test_douyin_handles_missing_dimensions_and_bad_variants():
    item={"video":{"play_addr":{"url_list":["https://x.douyinvod.com/default.mp4"]},
        "bit_rate":[None,{"bit_rate":"bad","play_addr":None},
                    {"bit_rate":"900000","play_addr":{"url_list":["https://x.douyinvod.com/high.mp4"]}}]}}
    assert douyin_browser_download._candidate_urls(item)[0].endswith("high.mp4")
