(() => {
  'use strict';
  const STATE_KEY = 'studycheck-pomodoro-state-v1';
  const HISTORY_KEY = 'studycheck-pomodoro-history-v1';
  const APPEARANCE_KEY = 'studycheck-appearance-v1';
  const dayKey = date => `${date.getFullYear()}-${String(date.getMonth()+1).padStart(2,'0')}-${String(date.getDate()).padStart(2,'0')}`;
  const defaults = {mode:'focus', running:false, remaining:1500, endsAt:0, completed:0, task:'', settings:{focus:25,short:5,long:15,interval:4,autoStart:false,sound:true,notify:false}};
  const $ = selector => document.querySelector(selector);
  const safeRead = (key, fallback) => { try { const value=JSON.parse(localStorage.getItem(key)||'null'); return value && typeof value==='object' ? value : fallback; } catch { return fallback; } };
  const clamp = (value,min,max,fallback) => { const number=Number(value); return Number.isFinite(number) ? Math.min(max,Math.max(min,Math.round(number))) : fallback; };
  let state = {...defaults, ...safeRead(STATE_KEY,{}), settings:{...defaults.settings,...(safeRead(STATE_KEY,{}).settings||{})}};
  let history = Array.isArray(safeRead(HISTORY_KEY,[])) ? safeRead(HISTORY_KEY,[]) : [];
  let ticker = 0;
  const durationSeconds = mode => state.settings[mode] * 60;
  const save = () => { try { localStorage.setItem(STATE_KEY,JSON.stringify(state)); localStorage.setItem(HISTORY_KEY,JSON.stringify(history.slice(-200))); } catch {} };
  const todayHistory = () => history.filter(item => item.day===dayKey(new Date()) && item.mode==='focus');
  const formatTime = seconds => `${String(Math.floor(Math.max(0,seconds)/60)).padStart(2,'0')}:${String(Math.max(0,seconds)%60).padStart(2,'0')}`;

  function normalize() {
    ['focus','short','long'].forEach((key,index) => state.settings[key]=clamp(state.settings[key],1,key==='focus'?120:60,[25,5,15][index]));
    state.settings.interval=clamp(state.settings.interval,2,10,4);
    if (!['focus','short','long'].includes(state.mode)) state.mode='focus';
    state.remaining=clamp(state.remaining,0,7200,durationSeconds(state.mode));
    state.completed=clamp(state.completed,0,9999,0);
  }

  function streakDays() {
    const days=new Set(history.filter(x=>x.mode==='focus').map(x=>x.day)); let streak=0; const cursor=new Date();
    if(!days.has(dayKey(cursor))) cursor.setDate(cursor.getDate()-1);
    while(days.has(dayKey(cursor))){streak++;cursor.setDate(cursor.getDate()-1);} return streak;
  }

  function render() {
    const total=durationSeconds(state.mode); const elapsed=Math.max(0,total-state.remaining); const progress=total?Math.min(1,elapsed/total):0;
    $('#focusTime').textContent=formatTime(state.remaining);
    $('#focusModeLabel').textContent=state.running?(state.mode==='focus'?'正在专注':state.mode==='short'?'短休息中':'长休息中'):(state.remaining<total?'已暂停':state.mode==='focus'?'准备专注':'准备休息');
    $('#focusDial').style.setProperty('--focus-progress',`${progress*360}deg`);
    $('#focusStart').textContent=state.running?'暂停':(state.remaining<total?'继续':'开始'+(state.mode==='focus'?'专注':'休息'));
    $('#focusTask').value=state.task||'';
    document.querySelectorAll('[data-focus-mode]').forEach(button=>button.classList.toggle('active',button.dataset.focusMode===state.mode));
    const sessions=todayHistory(); $('#focusRounds').textContent=sessions.length; $('#focusMinutes').textContent=sessions.reduce((sum,x)=>sum+Number(x.minutes||0),0); $('#focusStreak').textContent=streakDays();
    const dots=[...$('#focusCycleDots').children]; dots.forEach((dot,index)=>dot.classList.toggle('done',index<(state.completed%state.settings.interval)));
    const list=$('#focusHistory'); list.innerHTML=sessions.length?sessions.slice(-6).reverse().map(item=>`<li><time>${item.time}</time><span>${escapeText(item.task||'自由专注')}</span><b>${item.minutes} 分钟</b></li>`).join(''):'<li class="muted">还没有完成专注，开始第一轮吧。</li>';
    document.title=state.running?`${formatTime(state.remaining)} · ${state.mode==='focus'?'专注':'休息'} · StudyCheck`:'StudyCheck 学习实验平台';
  }

  function escapeText(text) { const node=document.createElement('span'); node.textContent=String(text); return node.innerHTML; }
  function syncRemaining() { if(state.running && state.endsAt){state.remaining=Math.max(0,Math.ceil((state.endsAt-Date.now())/1000)); if(state.remaining<=0) completeStage();} render(); }
  function setMode(mode, autoStart=false) { hideDoneCard(); state.mode=mode; state.remaining=durationSeconds(mode); state.running=autoStart; state.endsAt=autoStart?Date.now()+state.remaining*1000:0; save(); render(); }
  // 返回 false 表示「本次真的没响出来」：设备没有输出、浏览器拦截自动播放、
  // 音频上下文创建失败都可能。以前这里静默吞掉，学生只会以为是自己没听见。
  function chime() {
    if(!state.settings.sound) return true;
    try {
      const Ctx=window.AudioContext||window.webkitAudioContext;
      if(!Ctx) return false;
      const ctx=new Ctx();
      if(ctx.state==='suspended' && typeof ctx.resume==='function') ctx.resume().catch(()=>{});
      [660,880].forEach((frequency,index)=>{const osc=ctx.createOscillator(),gain=ctx.createGain();osc.frequency.value=frequency;gain.gain.setValueAtTime(.0001,ctx.currentTime+index*.18);gain.gain.exponentialRampToValueAtTime(.16,ctx.currentTime+index*.18+.02);gain.gain.exponentialRampToValueAtTime(.0001,ctx.currentTime+index*.18+.16);osc.connect(gain).connect(ctx.destination);osc.start(ctx.currentTime+index*.18);osc.stop(ctx.currentTime+index*.18+.18);});
      return true;
    } catch { return false; }
  }
  function notify(title,body) {
    if(!state.settings.notify) return;
    if(window.Notification?.permission!=='granted') return;
    try { new Notification(title,{body}); } catch {}
  }

  // 一轮结束不再「悄悄切到下一个阶段」：学生常常正在看视频，回过神来
  // 计时器已经归零重开，等于白做。这里停下来问一句，并给两个出口。
  let doneTimer=0;
  const doneCard=()=>$('#focusDoneCard');
  function hideDoneCard() { const card=doneCard(); if(card) card.hidden=true; clearTimeout(doneTimer); }
  function showDoneCard(finished, next, soundOk) {
    const card=doneCard(); if(!card) return;
    const sessions=todayHistory();
    const minutes=sessions.reduce((sum,item)=>sum+Number(item.minutes||0),0);
    const primary=card.querySelector('#focusDonePrimary');
    const secondary=card.querySelector('#focusDoneSecondary');
    const note=$('#focusDoneNote');
    if(finished==='focus'){
      $('#focusDoneTitle').textContent='这轮学习完成啦，休息一下吧～';
      $('#focusDoneHint').textContent=`今天第 ${sessions.length} 轮 · 累计 ${minutes} 分钟${next==='long'?' · 连做几轮了，来次长休息':''}`;
      primary.textContent=`开始 ${state.settings[next]} 分钟休息`;
      secondary.textContent='不休息，直接下一轮';
      card.dataset.primary=next; card.dataset.secondary='focus';
    } else {
      $('#focusDoneTitle').textContent='休息结束，回来继续吧';
      $('#focusDoneHint').textContent='接着上一轮继续，节奏别断。';
      primary.textContent='开始专注';
      secondary.textContent=`再休息 ${state.settings.short} 分钟`;
      card.dataset.primary='focus'; card.dataset.secondary='short';
    }
    if(note){
      if(state.settings.sound && !soundOk){ note.hidden=false; note.textContent='提示音暂不可用，请检查音频输出设备；计时和记录不受影响。'; }
      else if(state.settings.autoStart){ note.hidden=false; note.textContent='已按设置自动开始下一阶段，随时可以暂停。'; }
      else note.hidden=true;
    }
    card.hidden=false;
    clearTimeout(doneTimer);
    if(state.settings.autoStart) doneTimer=setTimeout(hideDoneCard,9000);
  }
  function completeStage() {
    const finished=state.mode;
    if(finished==='focus'){state.completed++; history.push({day:dayKey(new Date()),time:new Date().toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit'}),mode:'focus',minutes:state.settings.focus,task:state.task});}
    const soundOk=chime(); notify('StudyCheck 番茄钟',finished==='focus'?'专注完成，该休息一下了。':'休息结束，准备继续学习。');
    const next=finished==='focus'?(state.completed%state.settings.interval===0?'long':'short'):'focus';
    setMode(next,state.settings.autoStart);
    showDoneCard(finished,next,soundOk);
  }
  function toggle() {
    hideDoneCard();
    if(state.running){state.remaining=Math.max(0,Math.ceil((state.endsAt-Date.now())/1000));state.running=false;state.endsAt=0;}
    else{if(state.remaining<=0)state.remaining=durationSeconds(state.mode);state.running=true;state.endsAt=Date.now()+state.remaining*1000;}
    save();render();
  }

  function initAppearance() {
    const label=$('#colorPicker')?.closest('label'); if(!label)return;
    const holder=document.createElement('div'); holder.className='appearance-controls'; holder.innerHTML='<label>界面字号 <input id="uiFontSize" type="range" min="14" max="19" step="1"><output id="uiFontSizeValue"></output></label><fieldset><legend>信息密度</legend><button type="button" data-density="comfortable">舒适</button><button type="button" data-density="compact">紧凑</button></fieldset><fieldset><legend>工作区布局</legend><button type="button" data-layout="balanced">均衡</button><button type="button" data-layout="focus">专注</button></fieldset>';
    label.after(holder); const saved={fontSize:16,density:'comfortable',layout:'balanced',...safeRead(APPEARANCE_KEY,{})};
    const apply=()=>{document.documentElement.style.setProperty('--ui-font-size',`${saved.fontSize}px`);document.documentElement.dataset.density=saved.density;document.documentElement.dataset.layout=saved.layout;$('#uiFontSize').value=saved.fontSize;$('#uiFontSizeValue').value=`${saved.fontSize} px`;document.querySelectorAll('[data-density]').forEach(x=>x.classList.toggle('selected',x.dataset.density===saved.density));document.querySelectorAll('[data-layout]').forEach(x=>x.classList.toggle('selected',x.dataset.layout===saved.layout));try{localStorage.setItem(APPEARANCE_KEY,JSON.stringify(saved));}catch{}};
    $('#uiFontSize').addEventListener('input',e=>{saved.fontSize=clamp(e.target.value,14,19,16);apply();}); document.querySelectorAll('[data-density]').forEach(x=>x.addEventListener('click',()=>{saved.density=x.dataset.density;apply();})); document.querySelectorAll('[data-layout]').forEach(x=>x.addEventListener('click',()=>{saved.layout=x.dataset.layout;apply();})); apply();
  }

  document.addEventListener('DOMContentLoaded',()=>{
    normalize(); ['focus','short','long'].forEach(mode=>$('#'+(mode==='focus'?'focusDuration':mode+'Duration')).value=state.settings[mode]); $('#longInterval').value=state.settings.interval; $('#focusAutoStart').checked=state.settings.autoStart; $('#focusSound').checked=state.settings.sound; $('#focusNotify').checked=state.settings.notify;
    document.querySelectorAll('[data-focus-mode]').forEach(button=>button.addEventListener('click',()=>setMode(button.dataset.focusMode,false))); $('#focusStart').addEventListener('click',toggle); $('#focusReset').addEventListener('click',()=>setMode(state.mode,false)); $('#focusSkip').addEventListener('click',completeStage);
    // 完成卡的两个出口：主按钮走「推荐的下一阶段」，次按钮走「另一个选择」。
    // 两者都直接开始计时，不再让学生回到面板上再找一次按钮。
    document.querySelectorAll('#focusDonePrimary,#focusDoneSecondary').forEach(button=>button.addEventListener('click',()=>{
      const card=doneCard(); if(!card) return;
      const mode=button.id==='focusDonePrimary'?card.dataset.primary:card.dataset.secondary;
      setMode(['focus','short','long'].includes(mode)?mode:'focus',true);
    })); $('#focusTask').addEventListener('input',e=>{state.task=e.target.value;save();});
    [['focusDuration','focus',1,120],['shortDuration','short',1,60],['longDuration','long',1,60],['longInterval','interval',2,10]].forEach(([id,key,min,max])=>$('#'+id).addEventListener('change',e=>{state.settings[key]=clamp(e.target.value,min,max,defaults.settings[key]);if(key===state.mode&&!state.running)state.remaining=durationSeconds(state.mode);save();render();}));
    ['AutoStart','Sound','Notify'].forEach(name=>$('#focus'+name).addEventListener('change',async e=>{const key=name.charAt(0).toLowerCase()+name.slice(1);if(key==='notify'&&e.target.checked&&window.Notification?.permission==='default')e.target.checked=(await Notification.requestPermission())==='granted';state.settings[key]=e.target.checked;save();}));
    $('#focusClearHistory').addEventListener('click',()=>{history=history.filter(x=>x.day!==dayKey(new Date()));save();render();});
    document.addEventListener('keydown',e=>{if(e.code==='Space'&&e.altKey){e.preventDefault();toggle();}});
    initAppearance(); syncRemaining(); ticker=setInterval(()=>{ $('#focusLiveClock').textContent=new Date().toLocaleTimeString('zh-CN',{hour12:false}); syncRemaining(); },1000);
    document.addEventListener('visibilitychange',()=>{if(!document.hidden)syncRemaining();}); window.addEventListener('beforeunload',save);
  });
})();
