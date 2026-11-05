import zipfile,pathlib,hashlib
root=pathlib.Path(__file__).parent
source=root/'个人作业包_20261030_StudyCheck兼容修正版.zip'
summary=root/'个人作业MD汇总_20261030.md'
out=root/'个人作业MD汇总_含79份个人MD_20261030.zip'
with zipfile.ZipFile(source) as zin,zipfile.ZipFile(out,'w',compression=zipfile.ZIP_DEFLATED) as zout:
 zout.writestr('00_仅供核对_个人作业MD汇总_请勿导入.md',summary.read_bytes())
 for entry in zin.infolist():
  if entry.is_dir():continue
  basename=pathlib.PurePosixPath(entry.filename).name
  if basename=='README.md':zout.writestr('README.md',zin.read(entry))
  elif basename.endswith('.md'):zout.writestr('01_学生个人MD_只导入本人文件/'+basename,zin.read(entry))
with zipfile.ZipFile(out) as z:
 assert z.testzip() is None
 assert sum(n.startswith('01_学生个人MD_只导入本人文件/') for n in z.namelist())==79
 print('PACKAGE',out,'FILES',len(z.namelist()),'SIZE',out.stat().st_size,'SHA256',hashlib.sha256(out.read_bytes()).hexdigest())
