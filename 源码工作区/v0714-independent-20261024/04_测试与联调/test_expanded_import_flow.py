import pathlib,tempfile,zipfile,sys,json
root=pathlib.Path(__file__).parent;sys.path.insert(0,str(root.parent/'03_前端'))
import storage.path_context as pc
from tempfile import TemporaryDirectory
with TemporaryDirectory(prefix='sc-expanded-import-') as td:
 base=pathlib.Path(td);pc.USER_DATA_DIR=base/'user_data';pc.CONFIG_DIR=pc.USER_DATA_DIR/'config';pc.DATA_DIR=pc.USER_DATA_DIR/'data';pc.DOWNLOADS_DIR=pc.USER_DATA_DIR/'downloads';pc.REPORTS_DIR=pc.USER_DATA_DIR/'reports';pc.LOGS_DIR=pc.USER_DATA_DIR/'logs';pc.USER_RUNTIME_DIR=pc.USER_DATA_DIR/'runtime';pc.LEARNING_TASK_CONFIG_DIR=pc.DATA_DIR/'learning_task_configs';pc.DB_PATH=pc.DATA_DIR/'homework.db';pc.CONFIG_PATH=pc.CONFIG_DIR/'settings.json';pc.CLIENT_CONFIG_PATH=pc.CONFIG_DIR/'client_settings.json';pc.UI_STATE_PATH=pc.CONFIG_DIR/'ui_state.json'
 from workflows import task_config_generate,import_md
 from services import codex_service
 codex_service.find_codex_command=lambda:None
 archive=zipfile.ZipFile(root/'个人作业MD汇总_逐集版_20261030.zip')
 manifest={x['id']:x for x in json.loads((root/'个人作业逐集版_清单.json').read_text(encoding='utf8'))}
 for sid in ('26-FD-001','26-GH-002','26-GH-007','26-GL-013'):
  name=next(n for n in archive.namelist() if n.startswith('01_') and sid in n);path=base/pathlib.PurePosixPath(name).name;path.write_bytes(archive.read(name))
  result=task_config_generate.initialize_course(path)
  got=result.get('total_count');expected=manifest[sid]['episodes'];assert got==expected,(sid,got,expected)
  fields=result['task_config']['homework_fields'];assert len(fields)==3,(sid,len(fields))
  print('IMPORT_PASS',sid,'VIDEOS',got,'FIELDS',len(fields),'SOURCE',result.get('task_config_runtime_source'))
