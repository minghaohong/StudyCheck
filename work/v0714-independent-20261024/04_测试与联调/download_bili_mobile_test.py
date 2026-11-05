import urllib.request,json,re,pathlib
bvid='BV1Xa4y1k7LU'; ua='Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36'
page=f'https://m.bilibili.com/video/{bvid}'
def get(url,referer=None):
 h={'User-Agent':ua}
 if referer:
  h['Referer']='https://www.bilibili.com/'
  h['Origin']='https://www.bilibili.com'
  h['Range']='bytes=0-1023'
 return urllib.request.urlopen(urllib.request.Request(url,headers=h),timeout=20)
html=get(page).read().decode('utf-8','replace'); cid=re.search(r'"cid":(\d+)',html).group(1)
api=f'https://api.bilibili.com/x/player/playurl?bvid={bvid}&cid={cid}&qn=16&fnval=0'; data=json.load(get(api,page));assert data['code']==0,data
print('MEDIA_HOSTS',[__import__('urllib.parse',fromlist=['urlparse']).urlparse(u).hostname for u in [data['data']['durl'][0]['url']]+data['data']['durl'][0].get('backup_url',[])]);media=data['data']['durl'][0]['url'];out=pathlib.Path(__file__).with_name('bili_real_download_test.mp4')
response=None
for candidate in [media]+data['data']['durl'][0].get('backup_url',[]):
 try:
  response=get(candidate,page);break
 except Exception as exc:print('CDN_FAILED',__import__('urllib.parse',fromlist=['urlparse']).urlparse(candidate).hostname,str(exc)[:70])
if response is None:raise RuntimeError('All media CDNs failed')
with response,out.open('wb') as file:
 print('MEDIA_HTTP',response.status,'CONTENT_LENGTH',response.headers.get('Content-Length'),'DURATION_MS',data['data']['timelength'])
 while True:
  chunk=response.read(1024*1024)
  if not chunk:break
  file.write(chunk)
print('SAVED',out,'BYTES',out.stat().st_size)




