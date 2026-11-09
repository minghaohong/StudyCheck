import zipfile,xml.etree.ElementTree as E,re
p=r'D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\msg\file\2026-10\课程选择.xlsx';n={'x':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
with zipfile.ZipFile(p) as z:
 strings=[''.join(x.itertext()) for x in E.fromstring(z.read('xl/sharedStrings.xml')).findall('x:si',n)]
 for idx in (3,4):
  print('SHEET',idx)
  for row in E.fromstring(z.read(f'xl/worksheets/sheet{idx}.xml')).findall('.//x:sheetData/x:row',n):
   d={}
   for c in row.findall('x:c',n):
    v=c.find('x:v',n)
    if v is not None:d[re.match('[A-Z]+',c.get('r')).group()]=strings[int(v.text)] if c.get('t')=='s' else v.text
   text=' '.join(d.values())
   if any(k in text for k in ('26-GH-002','26-GH-028','26-GL-013','26-GL-015','C3-B02','C3-01','gyZL9X9')):print(d)
