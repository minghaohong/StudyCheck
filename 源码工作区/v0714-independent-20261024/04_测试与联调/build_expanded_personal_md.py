from __future__ import annotations
import json,math,pathlib,zipfile,re,hashlib
root=pathlib.Path(__file__).parent
mapping=json.loads((root/'student_playlist_mapping_20261030.json').read_text(encoding='utf8'))
out=root/'个人作业MD汇总_逐集版_20261030.zip'
summary=root/'个人作业MD汇总_逐集版_20261030.md'
rows=[];full=[];members=[]

def safe(value):
 return str(value or '').replace('|','｜').replace('\r',' ').replace('\n',' ').strip()
def chunks(episodes, slots):
 total=sum(max(1,e['seconds']) for e in episodes)
 result=[[] for _ in range(slots)];index=0;running=0
 for episode in episodes:
  # 只在本学习阶段已有内容时切换，保证顺序且不拆一集。
  if index<slots-1 and result[index] and running>=total*(index+1)/slots:
   index+=1
  result[index].append(episode);running+=max(1,episode['seconds'])
 return result

def make_md(s):
 episodes=[]
 for resource in s['resources']:
  bvid=resource['bvid']
  for page in resource['page_titles_and_seconds']:
   episodes.append({'bvid':bvid,'page':int(page['page']),'part':safe(page['part']),'seconds':int(page.get('seconds',page.get('duration',0)))})
 assert len(episodes)==sum(len(r['target_pages']) for r in s['resources'])
 slots=12 if re.search(r'周[日天].{0,3}休息',s['availability_raw']) else 14
 groups=chunks(episodes,slots)
 lines=[f"# {s['student_name']}｜个人课程逐集学习作业",'',
 f"> 学员编号：{s['student_id']}　学校：{s['school']}　方向：{safe(s['direction'])}",
 '> 课程入口是合集，不等于一集。以下每条 `?p=N` 才是一集学习任务；按选课表明确范围生成，未把整个合集额外算入。','',
 '## 课程与原表要求','',
 '| 项目 | 原表内容 |','|---|---|',
 f"| 唯一课程编号 | {safe(s['course_id'])} |",
 f"| 课程名与作者 | {safe(s['course_title_author'])} |",
 f"| 明确分集范围 | {safe(s['episode_range_raw'])} |",
 f"| 视频总小时 | {safe(s['total_hours_raw'])} |",
 f"| 两周可用学习时段 | {safe(s['availability_raw'])} |",
 f"| AI 辅助学习要求 | {safe(s['ai_help_raw'])} |",
 f"| 已有基础 | {safe(s['foundation'])} |",
 f"| 设备与软件 | {safe(s['device_software_raw'])} |",
 f"| 选课类型 | {safe(s['selection_type_raw'])} |",
 f"| 需要补的知识或帮助 | {safe(s['needed_knowledge_raw'])} |",
 f"| 本人确认状态 | {safe(s['confirmation_raw'])} |",'',
 '## 课程入口与核对依据','']
 for resource in s['resources']:
  lines.append(f"- {resource['verified_title']}（{resource['bvid']}）：选定 P{resource['target_first_page']}–P{resource['target_last_page']}，实际计入 {len(resource['target_pages'])} 集；合集目录共 {resource['total_pages']} 集。")
 # 时长说明：分集实测合计与原表登记差异 >15% 时写明拆解，避免学生困惑
 try:
  stated=float(str(s['total_hours_raw']).replace(',','.').replace('..','.'))
 except Exception:
  stated=0
 if stated:
  parts=[]
  computed=0.0
  for r in s['resources']:
   pages=set(r['target_pages'])
   secs=sum(int(p.get('seconds') or p.get('duration') or 0) for p in r['page_titles_and_seconds'] if p['page'] in pages)
   computed+=secs/3600
   parts.append(f"{r['verified_title'][:18]} {secs/3600:.2f}h")
  if abs(computed-stated)/stated>0.15:
   lines.extend(['',f'> 时长说明：按选定分集实测合计 {computed:.2f} 小时（{" + ".join(parts)}）；原表登记 {stated:.2f} 小时。差额来自分集范围与登记口径不同，请以逐集任务为准按需推进。'])
 if s.get('source_correction'):
  c=s['source_correction'];basis=c.get('basis') if isinstance(c,dict) else str(c)
  lines.extend(['',f'> 原表链接/编号补正依据：{safe(basis)}'])
  if isinstance(c,dict) and c.get('note'):lines.append(f"> 保留待核说明：{safe(c['note'])}")
 lines.extend(['','## 两周学习安排','',
 '以下 Day 只是按所选分集实际视频时长均分出的**学习阶段建议**，方便分批推进，**不是强制日期、作息要求或截止时间**。你可以完全按自己的节奏安排：白天没空就晚上做，晚上没空半夜做也可以，周末集中做也行，阶段之间可以提前或顺延——**只要在两周内把全部逐集任务做完即可**。软件按单个分集计任务，随时可以只下载当前要学的那几集。',''])
 for i,group in enumerate(groups,1):
  minutes=round(sum(e['seconds'] for e in group)/60)
  lines.extend([f'### Day{i:02d}｜第 {i} 个学习阶段（约 {minutes} 分钟，{len(group)} 集）',''])
  for e in group:
   mm,ss=divmod(e['seconds'],60)
   lines.append(f"- P{e['page']:03d} {e['part']}｜{mm}:{ss:02d}｜https://www.bilibili.com/video/{e['bvid']}/?p={e['page']}")
  lines.append('')
 lines.extend(['> 两周课程学习完成后按本人实际观看、编程和复盘情况填写，不得把预填课程信息当作作答。','',
 '## 作业填写项','',
 '1. 学习总结','不少于 80 字，列出至少两个具体知识点，并说明本人实际完成的分集与练习。',
 '2. 遇到的问题','描述一个真实问题、尝试过的处理方法和当前结果。',
 '3. 改进计划','写明下一次行动、预计完成时间和检查方法。','',
 '## 学生自查规则','',
 '三个填写项都不能为空；学习总结不少于 80 字且至少包含两个明确知识点；遇到的问题写明具体疑问与引发它的内容；改进计划写明具体行动、预计完成时间和检查方法。',
 '自查只评估本次提交的内容，**不要求提供“已修改过”的证据**；如你已按建议修改过，可在答案里说明，但不作为本次通过条件。','',
 '## 自查与提交要求','',
 '- 只按本人明确选定的分集计入学习任务，不要求观看合集里未选的其他集。',
 '- 保存本人真实答案后再运行自查；教师可依据实际学习记录、代码或笔记核验。',
 '- 学习时间完全自由：不限定每天几点学、也不限定哪天学，两周内完成全部逐集任务即可。',
 '- 总结、问题和计划均不得留空；学习总结不少于 80 字。',''])
 return '\n'.join(lines),len(episodes),len(groups)
with zipfile.ZipFile(out,'w',compression=zipfile.ZIP_DEFLATED) as z:
 z.writestr('README.md','# 逐集个人作业包\n\n仅导入“01_学生个人MD”内本人姓名对应的 MD。00_汇总文件仅供教师核对，不要导入软件。课程入口已展开为明确 `?p=N` 分集；学习时段、课程要求保留选课表原文。\n\n按 2026-10-30 的 B站移动页真实目录生成。孟楠和黄奕童的缺失入口按用户授权从课程库/相同课程补齐并注明；张宸豪首链接按“自荐分集”页纠正；邢一文短链解析到 BV1th411z7sn。\n')
 for s in mapping['students']:
  md,count,slots=make_md(s);sid=s['student_id'];name=s['student_name']
  fname=f'{sid}_{name}_逐集个人作业.md'
  z.writestr('01_学生个人MD/'+fname,md.encode('utf8'))
  rows.append(f'| {sid} | {name} | {s["school"]} | {count} | {slots} | {s["status"]} |')
  full.append(f'## {sid} {name}\n\n~~~markdown\n{md}\n~~~')
  members.append({'id':sid,'name':name,'episodes':count,'slots':slots,'sha256':hashlib.sha256(md.encode()).hexdigest()})
 head='# 个人作业 MD 汇总（逐集版，2026-10-30）\n\n> 本汇总仅供教师核对，不要导入 StudyCheck。学生只导入压缩包中本人单独的 MD。\n\n| 编号 | 姓名 | 学校 | 实际目标分集 | 学习阶段 | 映射依据 |\n|---|---|---|---:|---:|---|\n'
 summary.write_text(head+'\n'.join(rows)+'\n\n# 各人完整 MD\n\n'+'\n\n---\n\n'.join(full)+'\n',encoding='utf8')
 z.writestr('00_汇总_请勿导入.md',summary.read_bytes())
 assert z.testzip() is None
(root/'个人作业逐集版_清单.json').write_text(json.dumps(members,ensure_ascii=False,indent=2),encoding='utf8')
print('PACKAGE',out,'STUDENTS',len(members),'EPISODES',sum(m['episodes'] for m in members),'BYTES',out.stat().st_size)


