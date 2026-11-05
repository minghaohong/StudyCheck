import zipfile,tempfile,pathlib,json,sys,re,collections
root=pathlib.Path(__file__).parent;sys.path.insert(0,str(root.parent/'03_前端'))
from learning import md_parser,video_items
from workflows.task_config_generate import generate_local_config
manifest={x['id']:x for x in json.loads((root/'个人作业逐集版_清单.json').read_text(encoding='utf8'))}
package=root/'个人作业MD汇总_逐集版_20261030.zip'
with zipfile.ZipFile(package) as z,tempfile.TemporaryDirectory(prefix='sc-playlist-md-') as temp:
 assert z.testzip() is None
 names=[n for n in z.namelist() if n.startswith('01_学生个人MD/') and n.endswith('.md')]
 assert len(names)==79
 failures=[];total=0;max_bytes=0
 for name in names:
  sid=pathlib.PurePosixPath(name).name.split('_',1)[0];p=pathlib.Path(temp)/pathlib.PurePosixPath(name).name;p.write_bytes(z.read(name))
  max_bytes=max(max_bytes,p.stat().st_size)
  items=md_parser.extract_video_items(p);config=generate_local_config(p);structure=md_parser.analyze_markdown_structure(p)
  expected=manifest[sid];total+=len(items)
  if len(items)!=expected['episodes']:failures.append((sid,'episode_count',len(items),expected['episodes']))
  days={x['day_key'] for x in items}
  if len(days)!=expected['slots']:failures.append((sid,'day_count',len(days),expected['slots']))
  if any(not re.search(r'\?p=\d+$',x['url']) for x in items):failures.append((sid,'not_explicit_part'))
  fields=[x['label'] for x in (config or {}).get('homework_fields',[])]
  if len(fields)!=3 or not all(k in fields[i] for i,k in enumerate(('学习总结','遇到的问题','改进计划'))):failures.append((sid,'fields',fields))
  if not structure['ok']:failures.append((sid,'structure',structure['issues']))
 print('TESTED',len(names),'TOTAL_TASKS',total,'MAX_MD_BYTES',max_bytes,'FAILURES',len(failures))
 for x in failures[:20]:print('FAIL',x)
 if failures:raise SystemExit(1)
