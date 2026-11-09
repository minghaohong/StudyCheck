from __future__ import annotations
import pathlib,json,re,zipfile,xml.etree.ElementTree as ET,unicodedata,collections
root=pathlib.Path(__file__).parent
probe=json.loads((root/'bili_playlist_probe_20261030.json').read_text(encoding='utf8'))
meta=probe['results'];student_bvs=probe['student_bvs'];ns={'x':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
xlsx=pathlib.Path(r'D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\msg\file\2026-10\课程选择.xlsx')
with zipfile.ZipFile(xlsx) as z:
 strings=[''.join(si.itertext()) for si in ET.fromstring(z.read('xl/sharedStrings.xml')).findall('x:si',ns)]
 def read_sheet(idx):
  out=[]
  for row in ET.fromstring(z.read(f'xl/worksheets/sheet{idx}.xml')).findall('.//x:sheetData/x:row',ns):
   d={}
   for c in row.findall('x:c',ns):
    v=c.find('x:v',ns)
    if v is not None:d[re.match(r'[A-Z]+',c.get('r')).group()]=strings[int(v.text)] if c.get('t')=='s' else v.text
   out.append(d)
  return out
 rows={r['A']:r for r in read_sheet(1) if str(r.get('A') or '').startswith('26-')}
 catalog={r.get('A'):r for r in read_sheet(3) if r.get('A')}
 recommend={r.get('A'):r for r in read_sheet(4) if r.get('A')}
fields={'A':'student_id','B':'school','C':'student_name','D':'direction','E':'foundation','F':'course_id','G':'course_title_author','H':'source_urls_raw','I':'episode_range_raw','J':'total_hours_raw','K':'ai_help_raw','L':'device_software_raw','M':'availability_raw','N':'selection_type_raw','O':'needed_knowledge_raw','P':'confirmation_raw'}
range_re=re.compile(r'(?i)p\s*(\d+)\s*(?:-|—|–|~|～|至|到|一|‑|‐)\s*p?\s*(\d+)')
all_students=[]
for sid,r in rows.items():
 record={v:r.get(k,'') for k,v in fields.items()}
 bvs=student_bvs.get(sid,[])
 if sid=='26-GH-002':
  bvs=['BV1g4411H78N','BV1et411b73Z']
  record['source_correction']={'basis':'课程选择.xlsx 自荐分集 sheet，学员编号 26-GH-002','corrected_urls_raw':recommend[sid]['E'],'corrected_total_hours_raw':recommend[sid]['F'],'primary_sheet_urls_raw':r.get('H',''),'primary_sheet_total_hours_raw':r.get('J','')}
 raw=r.get('I','')
 clean=unicodedata.normalize('NFKC',raw)
 clean=re.sub(r'[（(][^（）()]*不学[^（）()]*[）)]','',clean)
 ranges=[(int(a),int(b)) for a,b in range_re.findall(clean)]
 resources=[];errors=[];status='auto_verified'
 if sid=='26-GH-028':errors.append('原表有黑马 Python P1-98，但 URL 缺少对应课程入口')
 if sid=='26-GL-015':errors.append('原表同时要求叶江航全部与江协科技 P1-32，只有叶江航 19 集入口，江协链接缺失')
 if not bvs:errors.append('短链接 b23.tv 当前不可解析成 BV，不能确认分集')
 if len(bvs)==1 and re.search(r'\b1-1\s*(?:至|～|~)\s*(?:13-1|15-2)\b',raw):
  end_label='13-1' if '13-1' in raw else '15-2';pages=meta[bvs[0]]['pages']
  hits=[p['page'] for p in pages if re.search(r'^\['+re.escape(end_label)+r'\]',p['part'])]
  if len(hits)==1:ranges=[(1,hits[0])]
  else:errors.append('章节编号 '+end_label+' 不能唯一对应分集')
 if len(bvs)==1 and 'P1一P44' in raw:ranges=[(1,44)]
 if len(ranges)!=len(bvs):errors.append(f'分集范围段数 {len(ranges)} 与 BV 入口数 {len(bvs)} 不同')
 assignments={};unused=list(bvs)
 if not errors:
  # 从精确页数优先配对；同一学生不复用同一个入口。随后按能容纳终点的最小合集配对。
  for a,b in ranges:
   if a<1 or b<a:errors.append('分集范围无效');break
   exact=[bv for bv in unused if meta[bv].get('page_count')==b]
   fit=exact or sorted((bv for bv in unused if meta[bv].get('page_count',0)>=b),key=lambda bv:meta[bv]['page_count'])
   if not fit:errors.append(f'P{a}-{b} 超出所有剩余入口页数');break
   bv=fit[0];unused.remove(bv);assignments[bv]=(a,b)
  if unused:errors.append('仍有未分配入口')
 for bv in bvs:
  item={'bvid':bv,'verified_title':meta[bv].get('title'),'total_pages':meta[bv].get('page_count')}
  if bv in assignments and not errors:
   a,b=assignments[bv];skip=[]
   if bv=='BV1qW4y1a7fU' and re.search(r'跳(?:过)?\s*[Pp]?5\s*[/、，,]\s*[Pp]?6',raw):skip=[5,6]
   item.update({'target_first_page':a,'target_last_page':b,'excluded_pages':skip,'target_pages':[x for x in range(a,b+1) if x not in skip],'page_titles_and_seconds':[{'page':p['page'],'part':p['part'],'seconds':p['duration'],'cid':p['cid']} for p in meta[bv]['pages'] if a<=p['page']<=b and p['page'] not in skip]})
  resources.append(item)
 if errors:status='needs_review'
 record.update({'status':status,'issues':errors,'resources':resources,'course_catalog_range':catalog.get(r.get('F',''),{}).get('F','')})
 all_students.append(record)
out={'source':'课程选择.xlsx 学生选课 sheet + 2026-10-30 B站移动页 pages','status_counts':dict(collections.Counter(x['status'] for x in all_students)),'students':all_students}
(root/'student_playlist_mapping_20261030.json').write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf8')
print('STATUS',out['status_counts'],'TOTAL_TARGET_PAGES',sum(len(y.get('target_pages',[])) for x in all_students for y in x['resources']))
for x in all_students:
 if x['status']!='auto_verified':print('REVIEW',x['student_id'],x['student_name'],'; '.join(x['issues']))


