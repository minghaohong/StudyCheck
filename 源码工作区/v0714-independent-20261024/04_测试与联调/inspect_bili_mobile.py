import urllib.request,re,json
u='https://m.bilibili.com/video/BV1Xa4y1k7LU';h=urllib.request.urlopen(urllib.request.Request(u,headers={'User-Agent':'Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36'}),timeout=10).read().decode('utf8','replace')
i=h.find('__INITIAL_STATE__');print('START',h[i:i+160]);print('CIDS',len(re.findall(r'"cid":\d+',h)))
m=re.search(r'window\.__INITIAL_STATE__\s*=\s*(\{.*?\})\s*;?\s*</script>',h)
pos=h.find('__INITIAL_STATE__=')+len('__INITIAL_STATE__=');d,end=json.JSONDecoder().raw_decode(h[pos:]);print('KEYS',list(d)[:20]);print('VIDEO_DATA_KEYS',list((d.get('videoData') or {}))[:20]);print('PAGES',len((d.get('videoData') or {}).get('pages') or []));print('PAGE_SAMPLE',((d.get('videoData') or {}).get('pages') or [])[:2]);
if m:
 d=json.loads(m.group(1));print('KEYS',list(d)[:20]);print('VIDEO_DATA_KEYS',list((d.get('videoData') or {}))[:20]);print('PAGES',len((d.get('videoData') or {}).get('pages') or []))

print('VIDEO_KEYS',list(d.get('video') or {})[:30]);print('VIDEO_SAMPLE',str(d.get('video'))[:700])
print('VIEWINFO_PAGES',len(d['video']['viewInfo'].get('pages') or []));print('FIRST',d['video']['viewInfo'].get('pages',[])[:2])
