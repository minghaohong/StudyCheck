import zipfile,pathlib,re,sys,tempfile
ROOT=pathlib.Path(__file__).resolve().parents[1]/'03_前端';sys.path.insert(0,str(ROOT))
from workflows.task_config_generate import generate_local_config
from learning import md_parser
URL_RE=re.compile(r'https?://[^\s<>"\'，。;；、]+')
source=pathlib.Path(r'D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\msg\file\2026-10\个人作业包_20261030.zip')
out=pathlib.Path(__file__).with_name('个人作业包_20261030_StudyCheck兼容修正版.zip')
fixed=[]
with zipfile.ZipFile(source) as zin,zipfile.ZipFile(out,'w',compression=zipfile.ZIP_DEFLATED) as zout,tempfile.TemporaryDirectory(prefix='sc-md-fixed-') as td:
 for entry in zin.infolist():
  if entry.is_dir():continue
  data=zin.read(entry)
  if entry.filename.endswith('README.md'):
   data=('''# 个人作业包（StudyCheck 兼容修正版）

79 份个人作业按《课程选择.xlsx》逐人生成。课程链接已拆为单独的视频 URL；作业填写项明确为学习总结、遇到的问题、改进计划三项。

注意：26-XH-020 曾梓贤在原表仍为“待本人填写”；26-GH-002 张宸豪的原表视频总小时为异常值 29..442778，需本人或教师核实。26-GH-001 的抖音个人主页不是视频作品页，未列为学习视频。

本包仅通过本地解析验证。B 站在当前网络返回页面 412、媒体 CDN 403，尚未通过真实下载及提交闭环。
''').encode('utf-8')
  if entry.filename.endswith('.md') and not entry.filename.endswith('README.md'):
   text=data.decode('utf-8-sig')
   start=text.find('### 课程链接')
   end=text.find('### 两周学习要求',start)
   if start < 0 or end < 0: raise RuntimeError('课程链接章节缺失: '+entry.filename)
   block=text[start:end]
   urls=[]
   for part in re.split(r'(?=https?://)',block):
    match=URL_RE.search(part)
    if match:
     url=match.group().rstrip(').,，。;；、')
     if url not in urls:urls.append(url)
   valid=[u for u in urls if md_parser.is_supported_video_url(u)]
   invalid=[u for u in urls if not md_parser.is_supported_video_url(u)]
   if not valid: raise RuntimeError('没有有效视频链接: '+entry.filename)
   replacement='### 课程链接\n\n'+'\n'.join('- '+u for u in valid)+'\n'
   if invalid:replacement+='\n> 原表含非视频作品页，未作为作业视频导入，请教师核对：'+', '.join(invalid)+'\n'
   text=text[:start]+replacement+'\n'+text[end:]
   if '26-XH-020_' in entry.filename:
    text=text.replace('《课程选择》表（本人已确认行）','《课程选择》表（待本人核对行）').replace('| 确认状态 | 待本人填写 |','| 确认状态 | 待本人填写（不得按已确认发放） |')
   if '26-GH-002_' in entry.filename:
    text=text.replace('| 视频总小时 | 29..442778 小时（原速） |',
                      '| 视频总小时 | 待本人核实（原表填写 29..442778，非有效数值） |')
   text=text.rstrip()+'''\n\n---\n\n## 作业填写项\n\n1. 学习总结\n请在实际学习后写不少于 80 字，并列出至少两个学到的具体知识点。\n2. 遇到的问题\n请描述一个真实问题、尝试过的处理方法和当前结果。\n3. 改进计划\n请写明下一次行动、预计完成时间和检查方法。\n'''
   data=text.encode('utf-8');fixed.append((entry.filename,data))
  zout.writestr(entry.filename,data)
 for name,data in fixed:
  p=pathlib.Path(td)/pathlib.PurePosixPath(name).name;p.write_bytes(data);c=generate_local_config(p)
  labels=[x['label'] for x in (c or {}).get('homework_fields',[])]
  if len(labels)!=3 or not all(k in labels[i] for i,k in enumerate(('学习总结','遇到的问题','改进计划'))):raise RuntimeError(f'{name}: {labels}')
print('OUTPUT',out,'FILES',len(fixed),'ALL_LOCAL_PARSE_THREE_FIELDS')

