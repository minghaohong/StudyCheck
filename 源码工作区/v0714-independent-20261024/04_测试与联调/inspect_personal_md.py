import zipfile
p=r'D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\msg\file\2026-10\个人作业包_20261030.zip'
with zipfile.ZipFile(p) as z:
 for n in [z.namelist()[0],z.namelist()[-1]]:
  print('FILE',n);print(z.read(n).decode('utf-8')[:4500])
