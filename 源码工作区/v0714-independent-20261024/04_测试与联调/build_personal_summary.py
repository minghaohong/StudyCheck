import zipfile,pathlib,re
root=pathlib.Path(__file__).parent
package=root/'个人作业包_20261030_StudyCheck兼容修正版.zip'
summary=root/'个人作业MD汇总_20261030.md'
with zipfile.ZipFile(package) as z:
 entries=sorted((n for n in z.namelist() if n.endswith('.md') and not n.endswith('README.md')))
 rows=[];full=[]
 for n in entries:
  name=pathlib.PurePosixPath(n).name
  sid,person=name.split('_',2)[:2]
  text=z.read(n).decode('utf-8-sig').strip()
  school=re.search(r'\*\*学校\*\*：([^\u3000\r\n]+)',text)
  school=school.group(1).strip() if school else '待核对'
  url_count=len(re.findall(r'^- https?://',text,re.M))
  status='待本人核对' if sid=='26-XH-020' else '选课表已确认'
  if sid=='26-GH-002':status+='；视频总小时待核实'
  rows.append(f'| {sid} | {person} | {school} | {url_count} | {status} |')
  full.append(f'## {sid} {person}\n\n> 以下为单人 MD 完整原文；单独导入请使用压缩包内对应文件。\n\n~~~markdown\n{text}\n~~~')
 header='# 个人作业 MD 汇总（2026-10-30）\n\n> 本文仅用于集中核对与移交，**不要导入 StudyCheck**。学生应从个人作业压缩包中选择本人单独的 MD 文件导入。\n\n数据来源：《课程选择.xlsx》；79 人，修正版共 135 条独立视频链接。未做真实视频下载或云端提交验收。\n\n| 编号 | 姓名 | 学校 | 视频链接数 | 数据状态 |\n|---|---|---|---:|---|\n'
 summary.write_text(header+'\n'.join(rows)+'\n\n---\n\n# 各人完整 MD\n\n'+'\n\n---\n\n'.join(full)+'\n',encoding='utf-8')
 print('SUMMARY',summary,'PEOPLE',len(rows),'BYTES',summary.stat().st_size)
