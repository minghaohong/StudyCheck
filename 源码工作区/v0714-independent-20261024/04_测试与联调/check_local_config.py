import zipfile,tempfile,pathlib,sys,json
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'03_前端'))
from learning import md_parser
from workflows.task_config_generate import generate_local_config
z=zipfile.ZipFile(r'D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\msg\file\2026-10\个人作业包_20261030.zip')
with tempfile.TemporaryDirectory() as d:
 for n in [x for x in z.namelist() if x.endswith('.md') and 'README' not in x][:3]:
  p=pathlib.Path(d)/pathlib.PurePosixPath(n).name;p.write_bytes(z.read(n));a=md_parser.analyze_markdown_structure(p);c=generate_local_config(p)
  print(p.name,'STRUCT',a['kind'],a['video_count'],a['ok'],'LOCAL',None if c is None else {'videos':len(c.get('video_tasks') or []),'fields':c.get('homework_fields'),'review':str(c.get('review_requirements_text'))[:100]})
