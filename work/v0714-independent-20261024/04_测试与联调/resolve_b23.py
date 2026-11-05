import urllib.request
u='https://b23.tv/gyZL9X9'
for method in ('HEAD','GET'):
 try:
  r=urllib.request.urlopen(urllib.request.Request(u,method=method,headers={'User-Agent':'Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36'}),timeout=10)
  print(method,r.status,r.url)
 except Exception as e:print(method,'ERROR',str(e)[:150])

