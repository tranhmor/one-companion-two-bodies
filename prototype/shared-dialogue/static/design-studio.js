/* Frontend demo only: no hardware, voice service, or model requests. */
(() => {
  'use strict';
  const $=id=>document.getElementById(id);
  const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const clone=value=>JSON.parse(JSON.stringify(value));
  const uid=()=>globalThis.crypto?.randomUUID?.()||'id-'+Date.now().toString(36)+'-'+Math.random().toString(36).slice(2);
  const now=()=>new Date().toISOString();
  const nameOf=body=>body==='mini'?'Mini':'Go2';
  const paths = {
    plus:'M12 5v14M5 12h14', close:'m6 6 12 12M6 18 18 6', play:'m8 5 11 7-11 7Z', stop:'M6 6h12v12H6Z',
    pause:'M8 5v14M16 5v14', swap:'M4 7h15m-4-4 4 4-4 4M20 17H5m4-4-4 4 4 4',
    export:'M12 16V3m-4 4 4-4 4 4M5 13v7h14v-7', import:'M12 3v13m-4-4 4 4 4-4M5 16v5h14v-5',
    save:'M5 3h12l4 4v14H3V3Zm2 0v6h10V3M7 21v-8h10v8', copy:'M8 8h13v13H8ZM3 16V3h13',
    help:'M9 9a3 3 0 1 1 4 3c-1 .5-1 1-1 2m0 3h.01M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z',
    robot:'M7 8V4m10 4V4M4 8h16v11H4ZM8 12h1m6 0h1M8 22h8', sound:'m3 9 5 0 5-4v14l-5-4H3Zm13-2q5 5 0 10m3-13q7 8 0 16',
    search:'M10 3a7 7 0 1 0 0 14 7 7 0 0 0 0-14Zm5 12 6 6', link:'m10 14 4-4m-6 6-2 2a4 4 0 0 1-6-6l5-5a4 4 0 0 1 6 0m2 2 2-2a4 4 0 0 1 6 6l-5 5a4 4 0 0 1-6 0',
    spark:'m12 2 2.5 7.5L22 12l-7.5 2.5L12 22l-2.5-7.5L2 12l7.5-2.5Z', cursor:'m5 3 14 10-7 1-3 7Z',
    nod:'M12 3v18m-4-4 4 4 4-4M8 7l4-4 4 4', tilt:'m6 5 12 14M4 11l2-6 6 1m0 12 6 1 2-6',
    wave:'M3 12q4-10 9 0t9 0', stretch:'M4 4l16 16M4 10V4h6m4 16h6v-6', heart:'M12 21 3 12C-4 3 9-2 12 7c3-9 16-4 9 5Z',
    turn:'M4 10a8 8 0 1 1 1 8M4 4v6h6', arrow:'M5 12h14m-5-5 5 5-5 5', delete:'M4 6h16M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7'
  };
  const icon = key => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[key] || paths.wave}"/></svg>`;

  function robotSVG(body) {
    if (body === 'mini') return `<svg class="robot-art" viewBox="0 0 130 110" aria-hidden="true"><ellipse cx="65" cy="100" rx="34" ry="5" fill="#d8c5ac" opacity=".25"/><path d="M35 97q1-24 30-24t30 24Z" fill="#fffdf6" stroke="#725f4d" stroke-width="1.4"/><rect x="57" y="66" width="16" height="15" rx="5" fill="#e7dfd2"/><g class="moving-part"><path class="antenna-left" d="m43 28-6-21m-3 5 7-1m-6 5 7-1" stroke="#766b5e" stroke-width="2"/><path class="antenna-right" d="m85 28 8-23m-5 7 8 1m-9 3 8 1" stroke="#766b5e" stroke-width="2"/><rect x="24" y="24" width="82" height="49" rx="18" fill="#fffdf9" stroke="#786c5e" stroke-width="1.5"/><circle cx="47" cy="47" r="14" fill="#353b35"/><circle cx="82" cy="47" r="14" fill="#353b35"/><path d="M61 47h7" stroke="#353b35" stroke-width="3"/><circle cx="51" cy="43" r="4" fill="white"/><circle cx="86" cy="43" r="4" fill="white"/><circle cx="42" cy="52" r="1.8" fill="#d5d9d1"/><circle cx="77" cy="52" r="1.8" fill="#d5d9d1"/></g></svg>`;
    return `<svg class="robot-art" viewBox="0 0 145 110" aria-hidden="true"><ellipse cx="71" cy="100" rx="52" ry="5" fill="#91a9b5" opacity=".2"/><path d="m42 62-9 18 6 18m65-36-7 18 7 18" fill="none" stroke="#4c565b" stroke-width="8" stroke-linejoin="round"/><g class="moving-part"><rect x="33" y="34" width="75" height="30" rx="10" fill="#ecefed" stroke="#68777a" stroke-width="1.5"/><path d="M40 35h61v7H40Z" fill="#a6afb1"/><rect x="15" y="37" width="31" height="29" rx="9" fill="#3e494f" stroke="#53626b" stroke-width="1.5"/><rect x="16" y="44" width="14" height="8" rx="3" fill="#7498b5"/><circle cx="21" cy="47" r="1.7" fill="#d6eaff"/><path d="m52 58-9 21 10 19m55-40-10 21 11 19" fill="none" stroke="#849397" stroke-width="9" stroke-linecap="round" stroke-linejoin="round"/><circle cx="52" cy="59" r="6" fill="#586870"/><circle cx="107" cy="59" r="6" fill="#586870"/><path d="m112 42 12-7" stroke="#5a6d77" stroke-width="3" stroke-linecap="round"/></g></svg>`;
  }

  // Reuses the action IDs and duration metadata of the existing console. Go2 times are preview placeholders.
  const catalog = {
    mini: [
      {id:'simple_nod',label:'点头',seconds:1.82,pose:'nod',symbol:'nod'},
      {id:'head_tilt_roll',label:'歪头摆动',seconds:1.84,pose:'tilt',symbol:'tilt'},
      {id:'cheerful1',label:'轻快摆动',seconds:2.8,pose:'sway',symbol:'wave'},
      {id:'dance1',label:'连续舞动',seconds:3.24,pose:'sway',symbol:'turn'}
    ],
    go2: [
      {id:'handshake',label:'抬脚打招呼',seconds:null,pose:'wave',symbol:'wave'},
      {id:'stretch',label:'伸展身体',seconds:null,pose:'nod',symbol:'stretch'},
      {id:'squat',label:'前后俯仰',seconds:null,pose:'nod',symbol:'nod'},
      {id:'sway',label:'左右摆身',seconds:null,pose:'sway',symbol:'wave'},
      {id:'twist',label:'原地转体',seconds:null,pose:'tilt',symbol:'turn'},
      {id:'heart',label:'比心',seconds:null,pose:'wave',symbol:'heart'},
      {id:'bow',label:'刨地',seconds:null,pose:'nod',symbol:'wave'}
    ]
  };
  const sounds = [{id:'soft',label:'短提示音',seconds:.35,frequencies:[520]}, {id:'rise',label:'上行双音',seconds:.6,frequencies:[440,660]}, {id:'low',label:'低柔短音',seconds:.5,frequencies:[280]}];
  const KEY='cross-embodiment-participant-studio-v3';
  const zero={yaw:0,pitch:0,roll:0,left:0,right:0,height:0};
  const controls={mini:[['pitch','抬头 / 低头',-25,25,'°'],['yaw','左右转头',-40,40,'°'],['roll','歪头',-20,20,'°'],['left','左触角',-35,35,'°'],['right','右触角',-35,35,'°']],go2:[['pitch','身体俯仰',-15,15,'°'],['roll','身体侧倾',-12,12,'°'],['yaw','身体转向',-25,25,'°'],['height','身体高度',-8,8,'cm']]};
  const makeMotion=(body,presetId)=>{const a=catalog[body].find(a=>a.id===presetId);return {id:uid(),kind:'preset',assetId:a.id,label:a.label,baseSeconds:a.seconds??3.5,speed:1,amplitude:1,repeat:1,body,pose:a.pose};};
  const makeWait=seconds=>({id:uid(),kind:'wait',label:'停顿',seconds});
  const bodyEmpty=()=>({motions:[],sounds:[],notes:''});
  const newDraft=()=>({id:uid(),name:'',brief:'',ownerIds:[],bodies:{mini:bodyEmpty(),go2:bodyEmpty()},createdAt:now(),updatedAt:now(),isExample:false});
  function seedExamples(){
    const a=newDraft();Object.assign(a,{id:'example-attention',name:'我听见啦',brief:'被呼唤时，表示自己已经注意到对方。',ownerIds:['DEMO-P01'],isExample:true});a.bodies.mini.motions=[{...makeMotion('mini','simple_nod'),speed:.85,amplitude:.7},makeWait(.8)];a.bodies.go2.motions=[{...makeMotion('go2','handshake'),speed:.85,amplitude:.65},makeWait(.8)];
    const b=newDraft();Object.assign(b,{id:'example-continue',name:'准备好，再继续',brief:'暂停结束时，轻轻邀请对方继续交流。',ownerIds:['DEMO-P02'],isExample:true});b.bodies.mini.motions=[{...makeMotion('mini','head_tilt_roll'),amplitude:.75},makeWait(1)];b.bodies.go2.motions=[{...makeMotion('go2','sway'),amplitude:.65},makeWait(1)];return [a,b];
  }
  let state={schema:3,profile:[],drafts:{},segments:[],library:seedExamples(),experiences:{}};
  try{const saved=JSON.parse(localStorage.getItem(KEY));if(saved?.schema===3&&Array.isArray(saved.profile)&&Array.isArray(saved.library)&&Array.isArray(saved.segments)&&saved.drafts&&saved.experiences)state=saved;}catch{}
  // Keep drafts and saved designs from the earlier three-page demo readable.
  for(const design of [...Object.values(state.drafts),...state.library])for(const body of ['mini','go2'])design.bodies[body].notes??='';
  const hasContent=d=>!!d.brief.trim()||['mini','go2'].some(b=>d.bodies[b].motions.length||d.bodies[b].sounds.length||d.bodies[b].notes?.trim());
  let currentPage='experience',activeBody='mini',assetMode='presets',libraryFilter='all',participantFilter='all',frame=0,runSerial=0,resolveRun=null,toastTimer=null,customEditor=null,audioContext=null,modalTrigger=null,rehearsal=null;
  const playingTones=new Set();
  const profileKey=()=>state.profile.length?[...state.profile].sort().join('+'):'guest';
  function draft(){const key=profileKey();return state.drafts[key]||=({...newDraft(),ownerIds:[...state.profile]});}
  function experience(){return state.experiences[profileKey()]||={body:'mini',messages:[]};}
  function persist(){try{localStorage.setItem(KEY,JSON.stringify(state));$('saveState').textContent='草稿已自动保存';}catch{$('saveState').textContent='存储不可用，请导出作品';}}
  function touch(){draft().updatedAt=now();persist();}
  function toast(text){$('toast').textContent=text;$('toast').hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('toast').hidden=true,3100);}
  function openModal(title,eyebrow,html,wide=false){if(!$('modal').open)modalTrigger=document.activeElement;stopPlayback(false);rehearsal=null;$('modal').classList.remove('dialog-rehearsal');$('modal').classList.toggle('dialog-wide',wide);$('modalTitle').textContent=title;$('modalEyebrow').textContent=eyebrow;$('modalContent').innerHTML=html;if(!$('modal').open)$('modal').showModal();}
  function closeModal(){stopPlayback(false);$('modal').close();customEditor=null;rehearsal=null;const target=modalTrigger?.isConnected&&modalTrigger.getClientRects().length?modalTrigger:document.querySelector('[data-page].active');target?.focus({preventScroll:true});}
  function renderProfile(){const text=state.profile.length?state.profile.join(' + '):'填写参与者编号';$('participantLabel').textContent=text;$('participantFooter').textContent=state.profile.length?'当前参与者：'+text+' · 保存的动作与方案将记录这些编号。':'填写编号后，动作段落与作品会记录对应参与者。';}
  function profileDialog(after){
    openModal('先记下参与者编号','PARTICIPANT ID',`<form id="profileForm" class="modal-form"><label for="profileIds">参与者编号<input class="participant-input" id="profileIds" value="${esc(state.profile.join(', '))}" placeholder="例如 P01, P02" required maxlength="60"></label><p class="profile-note">双人共创时用逗号分隔两个编号。自定义动作、保存的方案和导出文件都会记录这两个编号。使用研究编号即可。</p><div class="modal-actions"><span></span><button class="btn primary" type="submit">确认编号</button></div></form>`);
    $('profileForm').onsubmit=e=>{e.preventDefault();const ids=[...new Set($('profileIds').value.trim().split(/[\s,，、;+]+/).filter(Boolean).map(x=>x.toUpperCase()))];if(!ids.length||ids.length>2||ids.some(id=>!/^[-A-Z0-9_]{1,24}$/.test(id)||id.startsWith('DEMO-')))return toast('填写 1–2 个编号，可用字母、数字、横线和下划线');const wasGuest=!state.profile.length,old=draft(),oldExperience=experience();state.profile=ids;if(wasGuest&&!state.experiences[profileKey()]&&oldExperience.messages.length){state.experiences[profileKey()]=clone(oldExperience);for(const m of state.experiences[profileKey()].messages)if(m.kind==='human'){m.ownerIds=[...ids];m.label=ids.join(' + ');}}if(wasGuest&&!state.drafts[profileKey()]&&hasContent(old)){state.drafts[profileKey()]={...clone(old),ownerIds:[...ids]};}persist();closeModal();renderProfile();renderCompose();renderExperience();renderLibrary();after?.();};
  }
  function requireIds(action){if(!state.profile.length){profileDialog(action);return false;}action();return true;}
  function showPage(page){stopPlayback(false);currentPage=page;document.querySelectorAll('.page').forEach(el=>el.hidden=el.id!=='page-'+page);document.querySelectorAll('[data-page]').forEach(el=>{el.classList.toggle('active',el.dataset.page===page);el.setAttribute('aria-current',el.dataset.page===page?'page':'false');});if(page==='compose')renderCompose();if(page==='library')renderLibrary();if(page==='experience')renderExperience();}
  function renderExperience(){const x=experience();$('experienceStage').innerHTML=`<div class="experience-robot-pair"><div class="experience-robot ${x.body==='mini'?'active':''}">${robotSVG('mini')}<strong>Mini</strong></div><span class="experience-link"></span><div class="experience-robot ${x.body==='go2'?'active':''}">${robotSVG('go2')}<strong>Go2</strong></div></div>`;document.querySelectorAll('[data-experience-body]').forEach(b=>b.classList.toggle('active',b.dataset.experienceBody===x.body));$('conversationCount').textContent=x.messages.length?x.messages.length+' 条消息 · 同一段对话':'从一句话开始';$('experienceChat').innerHTML=x.messages.length?x.messages.map(m=>`<div class="chat-bubble ${m.kind==='human'?'human':m.kind==='event'?'event':''}">${m.label?'<small>'+esc(m.label)+'</small>':''}${esc(m.text)}</div>`).join(''):'<div class="chat-empty"><span>“</span><strong>先和 Mini 打个招呼</strong><p>说一句话，然后试试切换到 Go2。<br>话题会留在同一段对话中。</p></div>';$('experienceChat').scrollTop=$('experienceChat').scrollHeight;}
  function sendChat(text){const x=experience();x.messages.push({kind:'human',label:state.profile.length?state.profile.join(' + '):'你',text,ownerIds:[...state.profile],at:now()});x.messages.push({kind:'agent',body:x.body,label:nameOf(x.body)+' · 示例回复',text:`我记下了“${text.slice(0,100)}”。我们可以从这里继续。`,at:now()});persist();renderExperience();}
  function switchExperience(body){const x=experience();if(x.body===body)return;const previous=x.body;x.body=body;x.messages.push({kind:'event',text:nameOf(previous)+' → '+nameOf(body)+' · 对话背景保留',at:now()});const latest=[...x.messages].reverse().find(m=>m.kind==='human');x.messages.push({kind:'agent',body,label:nameOf(body)+' · 示例回复',text:latest?`刚才你提到“${latest.text.slice(0,100)}”。换了身体，我们接着这个话题聊。`:'现在通过这个身体和你交流。你想聊什么？',at:now()});persist();renderExperience();}
  function baseDuration(block){if(block.kind==='wait')return block.seconds;if(block.kind==='custom')return block.segment.frames.reduce((n,f)=>n+f.duration,0)+(block.segment.returnToRest ? 0.5 : 0);return block.baseSeconds;}
  function duration(block){return block.kind==='wait'?block.seconds:baseDuration(block)/block.speed*block.repeat;}
  function schedule(design,body){let cursor=0;const motions=design.bodies[body].motions.map(b=>{const item={...b,start:cursor,end:cursor+duration(b)};cursor=item.end;return item;});const sounds=design.bodies[body].sounds.map(s=>({...s,kind:'sound',start:s.delay,end:s.delay+s.seconds}));return{motions,sounds,total:Math.max(cursor,...sounds.map(s=>s.end),0)};}
  function poseAt(block,elapsed){
    if(block.kind==='wait')return {...zero};let pose={...zero};const totalBase=baseDuration(block),t=(elapsed*block.speed)%totalBase;
    if(block.kind==='custom'){let previous={...zero},sum=0;const frames=[...block.segment.frames];if(block.segment.returnToRest)frames.push({duration:.5,pose:{...zero}});for(const f of frames){if(t<=sum+f.duration){const k=Math.max(0,Math.min(1,(t-sum)/f.duration));for(const axis of Object.keys(zero))pose[axis]=(previous[axis]||0)+((f.pose[axis]||0)-(previous[axis]||0))*k;break;}sum+=f.duration;previous={...zero,...f.pose};}}
    else{const progress=t/totalBase,s=Math.sin(progress*Math.PI*2);if(block.pose==='nod')pose.pitch=s*(block.body==='mini'?15:10);if(block.pose==='tilt'){pose.roll=s*12;pose.yaw=s*10;}if(block.pose==='sway'){pose.yaw=s*18;pose.roll=s*8;pose.left=s*22;pose.right=-s*22;}if(block.pose==='wave'){pose.roll=s*7;pose.pitch=-Math.max(0,s)*8;pose.height=Math.max(0,s)*2;}}
    Object.keys(pose).forEach(axis=>pose[axis]*=block.amplitude);return pose;
  }
  function applyPose(host,body,pose){if(!host)return;const moving=host.querySelector('.moving-part');if(!moving)return;const {pitch,yaw,roll,height,left,right}={...zero,...pose};moving.style.transformOrigin='50% 65%';moving.style.transformBox='fill-box';moving.style.transform=`translate(${yaw*.12}px,${(body==='go2'?-height*1.6:0)+pitch*(body==='mini'?.28:.13)}px) rotate(${roll+(body==='go2'?pitch*.55:0)}deg) skewX(${yaw*.15}deg) scaleX(${1-Math.abs(yaw)*.003}) scaleY(${body==='mini'?1-Math.abs(pitch)*.004:1})`;host.querySelectorAll('.antenna-left,.antenna-right').forEach(a=>{a.style.transformBox='fill-box';a.style.transformOrigin='50% 100%';a.style.transform=`rotate(${a.classList.contains('antenna-left')?left:right}deg)`;});}
  function neutralRobots(){document.querySelectorAll('[data-pose-body]').forEach(h=>applyPose(h,h.dataset.poseBody,zero));document.querySelectorAll('.clip.playing').forEach(c=>c.classList.remove('playing'));}
  function stopPlayback(announce=true){runSerial++;cancelAnimationFrame(frame);frame=0;if(resolveRun){const done=resolveRun;resolveRun=null;done(false);}playingTones.forEach(o=>{try{o.stop();}catch{}});playingTones.clear();neutralRobots();$('stopButton').disabled=true;if(announce){$('playStatus').textContent='预览已停止。';if($('libraryPreviewStatus'))$('libraryPreviewStatus').textContent='预览已停止';}}
  function animate(seconds,onFrame){const token=runSerial;return new Promise(resolve=>{resolveRun=resolve;const start=performance.now();const draw=t=>{if(token!==runSerial)return;const elapsed=Math.min((t-start)/1000,seconds);onFrame(elapsed);if(elapsed>=seconds){resolveRun=null;frame=0;resolve(true);return;}frame=requestAnimationFrame(draw);};frame=requestAnimationFrame(draw);});}
  function tone(assetId){const s=sounds.find(s=>s.id===assetId)||sounds[0];try{audioContext||=new (window.AudioContext||window.webkitAudioContext)();audioContext.resume();s.frequencies.forEach((f,i)=>{const o=audioContext.createOscillator(),g=audioContext.createGain(),start=audioContext.currentTime+i*s.seconds/s.frequencies.length,end=start+s.seconds/s.frequencies.length;o.frequency.value=f;g.gain.setValueAtTime(0,start);g.gain.linearRampToValueAtTime(.055,start+.02);g.gain.exponentialRampToValueAtTime(.001,end);o.connect(g);g.connect(audioContext.destination);o.start(start);o.stop(end);playingTones.add(o);o.onended=()=>{playingTones.delete(o);o.disconnect();g.disconnect();};});}catch{toast('当前浏览器不能播放声音，仍可编辑声音轨。');}}
  async function previewDesign(design,bodies,onProgress){stopPlayback(false);const token=runSerial;if(!bodies.some(b=>schedule(design,b).total>0)){toast('先加入一个动作段落');return false;}$('stopButton').disabled=false;for(const body of bodies){if(token!==runSerial)return false;const t=schedule(design,body);if(!t.total)continue;const played=new Set();const ok=await animate(t.total,elapsed=>{neutralRobots();const active=t.motions.find(m=>elapsed>=m.start&&elapsed<m.end);if(active){document.querySelector(`[data-clip="${active.id}"]`)?.classList.add('playing');document.querySelectorAll(`[data-pose-body="${body}"]`).forEach(h=>applyPose(h,body,poseAt(active,elapsed-active.start)));}for(const s of t.sounds)if(elapsed>=s.start&&!played.has(s.id)){played.add(s.id);if($('soundEnabled').checked)tone(s.assetId);}const message=`${nameOf(body)} · ${active?.label||'收尾'} · ${elapsed.toFixed(1)} / ${t.total.toFixed(1)} s`;$('playStatus').textContent=message;if($('libraryPreviewStatus'))$('libraryPreviewStatus').textContent=message;onProgress?.({body,elapsed,total:t.total,label:active?.label||'收尾'});});if(!ok)return false;}neutralRobots();$('stopButton').disabled=true;$('playStatus').textContent='预览完成 · 可以继续调整，或保存到动作库。';if($('libraryPreviewStatus'))$('libraryPreviewStatus').textContent='两个身体的屏幕预览已完成';return true;}
  // Rehearsal uses the current pair's shared conversation; motion is always manual.
  function openRehearsal() {
    requireIds(() => {
      const design = clone(draft());
      if (!design.brief.trim()) {
        $('designBrief').focus();
        return toast('先写下这套表达的触发或意图');
      }
      if (!['mini', 'go2'].some(body => schedule(design, body).total || design.bodies[body].notes?.trim())) {
        return toast('先编排动作、声音，或填写空间等说明');
      }
      const conversation = experience();
      openModal('放回对话中试播', 'EXPRESSION IN CONTEXT', `
        <div class="rehearsal-intent"><span>这套表达的意图</span><p>${esc(design.brief)}</p></div>
        <ol id="rehearsalSteps" class="rehearsal-steps" aria-label="试播步骤"></ol>
        <div class="rehearsal-grid">
          <section class="rehearsal-stage-panel" aria-label="当前身体的表达">
            <div class="rehearsal-stage-heading"><span class="same-agent"><i></i>同一个 agent</span><label for="rehearsalFirstBody">开始身体<select id="rehearsalFirstBody"><option value="mini">Mini</option><option value="go2">Go2</option></select></label></div>
            <div id="rehearsalRobot" class="rehearsal-robot"></div>
            <div class="rehearsal-plan"><span id="rehearsalBodyLabel"></span><p id="rehearsalMotionSummary"></p></div>
            <div id="rehearsalContext" class="rehearsal-context"></div>
            <div class="rehearsal-meter" aria-hidden="true"><i id="rehearsalProgress"></i></div>
            <p id="rehearsalStatus" class="rehearsal-status" role="status"></p>
            <div class="rehearsal-play-controls"><button id="rehearsalPlay" class="btn primary"></button><button id="rehearsalStop" class="btn stop" hidden>${icon('stop')}停止</button></div>
            <label class="sound-toggle rehearsal-audio"><input type="checkbox" id="rehearsalSound">电脑提示音</label>
          </section>
          <section class="rehearsal-conversation" aria-label="接续对话">
            <div class="chat-heading"><h2>接着同一段交流</h2><span>与第一页共享对话</span></div>
            <div id="rehearsalChat" class="chat-stream" role="log" aria-live="polite" aria-relevant="additions text"></div>
            <form id="rehearsalChatForm" class="chat-composer"><label for="rehearsalInput">此刻的对话或情境</label><textarea id="rehearsalInput" rows="2" maxlength="500" placeholder="继续一句对话，或描述此刻发生的事…"></textarea><div><span>当这个表达意图出现时，由你决定试播时机。</span><button class="btn" type="submit" id="rehearsalSend">继续对话 ${icon('arrow')}</button></div></form>
            <div class="rehearsal-handoff" id="rehearsalHandoffPanel" hidden><p>准备好换一种身体继续交流了吗？</p><button id="rehearsalSwitch" class="btn"></button></div>
          </section>
        </div>
        <div class="rehearsal-footer"><span>示例对话 · 屏幕试播 · 切换身体后由你再次触发表达</span><button id="rehearsalReturn" class="btn">回到编排，继续调整 ${icon('arrow')}</button></div>
      `, true);
      $('modal').classList.add('dialog-rehearsal');
      rehearsal = {design, conversation, ownerIds: [...state.profile], firstBody: conversation.body, firstDone: false, switched: false, secondDone: false, busy: false, humansAtSwitch: 0, progress: 0, notice: ''};
      $('rehearsalFirstBody').value = conversation.body;
      $('rehearsalSound').checked = $('soundEnabled').checked;
      $('rehearsalSound').onchange = event => { $('soundEnabled').checked = event.target.checked; };
      $('rehearsalFirstBody').onchange = event => {
        if (!rehearsal || rehearsal.busy || rehearsal.firstDone) return;
        switchExperience(event.target.value);
        rehearsal.firstBody = event.target.value;
        rehearsal.notice = '';
        renderRehearsal();
        renderRehearsalChat();
      };
      $('rehearsalChatForm').onsubmit = event => {
        event.preventDefault();
        if (!rehearsal || rehearsal.busy) return;
        const text = $('rehearsalInput').value.trim();
        if (!text) return;
        sendChat(text);
        $('rehearsalInput').value = '';
        rehearsal.notice = '';
        renderRehearsal();
        renderRehearsalChat();
      };
      $('rehearsalPlay').onclick = playInConversation;
      $('rehearsalStop').onclick = () => stopPlayback();
      $('rehearsalSwitch').onclick = () => {
        const run = rehearsal;
        if (!run || run.busy || !run.firstDone || run.switched) return;
        run.humansAtSwitch = run.conversation.messages.filter(m => m.kind === 'human').length;
        run.switched = true;
        run.progress = 0;
        run.notice = '';
        switchExperience(run.firstBody === 'mini' ? 'go2' : 'mini');
        renderRehearsal();
        renderRehearsalChat();
        $('rehearsalInput').focus({preventScroll: true});
      };
      $('rehearsalReturn').onclick = closeModal;
      renderRehearsal();
      renderRehearsalChat();
    });
  }

  function renderRehearsalChat() {
    if (!rehearsal) return;
    const messages = rehearsal.conversation.messages;
    $('rehearsalChat').innerHTML = messages.length ? messages.map(message => {
      let label = message.label || '';
      if (message.kind === 'agent') {
        const body = message.body || (/^Go2/.test(label) ? 'go2' : 'mini');
        label = `同一 agent · 通过 ${nameOf(body)} · 示例回复`;
      }
      return `<div class="chat-bubble ${message.kind === 'human' ? 'human' : message.kind === 'event' ? 'event' : ''}">${label ? '<small>' + esc(label) + '</small>' : ''}${esc(message.text)}</div>`;
    }).join('') : '<div class="chat-empty"><span>“</span><strong>先给这套表达一个交流背景</strong><p>在下方说一句话，或描述当下的情境。<br>再选择表达出现的时刻。</p></div>';
    $('rehearsalChat').scrollTop = $('rehearsalChat').scrollHeight;
  }

  function renderRehearsal() {
    const run = rehearsal;
    if (!run) return;
    const body = run.conversation.body;
    const other = run.firstBody === 'mini' ? 'go2' : 'mini';
    const plan = run.design.bodies[body];
    const timed = schedule(run.design, body).total > 0;
    const hasPlan = timed || !!plan.notes?.trim();
    const humanCount = run.conversation.messages.filter(m => m.kind === 'human').length;
    const hasContext = run.switched ? humanCount > run.humansAtSwitch : humanCount > 0;
    const step = run.switched ? 2 : run.firstDone ? 1 : 0;
    $('rehearsalSteps').innerHTML = [`在 ${nameOf(run.firstBody)} 中试播`, '换身体，接着交流', `在 ${nameOf(other)} 中试播`].map((label, index) => `<li class="${index < step || run.secondDone ? 'done' : index === step ? 'active' : ''}" ${index === step ? 'aria-current="step"' : ''}><span>${index < step || run.secondDone ? '✓' : String(index + 1).padStart(2, '0')}</span>${label}</li>`).join('');
    $('rehearsalRobot').dataset.poseBody = body;
    $('rehearsalRobot').dataset.body = body;
    $('rehearsalRobot').innerHTML = robotSVG(body) + `<span>当前通过 <strong>${nameOf(body)}</strong> 表达</span>`;
    $('rehearsalBodyLabel').textContent = run.design.name || '当前方案';
    $('rehearsalMotionSummary').textContent = bodySummary(run.design, body) + (plan.sounds.length ? ' · 声音：' + plan.sounds.map(s => s.label).join('、') : '');
    $('rehearsalContext').innerHTML = plan.notes?.trim() ? `<span>空间 / 接触 / 外观</span><p>${esc(plan.notes)}</p>` : '<span>空间 / 接触 / 外观</span><p class="empty-context">此端未填写额外说明。</p>';
    $('rehearsalProgress').style.width = run.progress + '%';
    let guidance = run.switched ? `继续对话或描述新情境，再选择何时试播 ${nameOf(body)} 表达。` : hasContext ? '当这个意图出现在交流中时，点击下方按钮试播。' : '先继续一句对话，或描述发生了什么。';
    if (run.firstDone && !run.switched) guidance = '第一端已试播。准备好后，换一个身体继续交流。';
    if (run.switched && hasContext) guidance = '对话已继续。当同一表达意图再次出现时，可以试播这一端。';
    if (!hasPlan) guidance = '这一端尚未编排。可回到编排补充动作、声音或设计说明。';
    if (run.secondDone) guidance = '本次跨身体试播完成。可以回到编排，调整后再试。';
    $('rehearsalStatus').textContent = run.notice || guidance;
    $('rehearsalPlay').innerHTML = icon('play') + (timed ? `在此刻试播 ${nameOf(body)} 表达` : '在此刻展示设计说明');
    $('rehearsalPlay').disabled = run.busy || !hasPlan || !hasContext;
    $('rehearsalStop').hidden = !run.busy;
    $('rehearsalFirstBody').disabled = run.busy || run.firstDone || run.switched;
    $('rehearsalInput').disabled = $('rehearsalSend').disabled = run.busy;
    $('rehearsalHandoffPanel').hidden = !run.firstDone || run.switched;
    $('rehearsalSwitch').disabled = run.busy;
    $('rehearsalSwitch').innerHTML = icon('swap') + `切换到 ${nameOf(other)}，继续对话`;
  }

  async function playInConversation() {
    const run = rehearsal;
    if (!run || run.busy || $('rehearsalPlay').disabled) return;
    const body = run.conversation.body;
    const timed = schedule(run.design, body).total > 0;
    const trigger = [...run.conversation.messages].reverse().find(m => m.kind === 'human');
    run.busy = true;
    run.progress = 0;
    run.notice = `正在试播 ${nameOf(body)} 的非语言表达…`;
    renderRehearsal();
    const complete = timed ? await previewDesign(run.design, [body], ({elapsed, total, label}) => {
      if (rehearsal !== run) return;
      run.progress = elapsed / total * 100;
      $('rehearsalProgress').style.width = run.progress + '%';
      $('rehearsalStatus').textContent = `${nameOf(body)} · ${label} · ${elapsed.toFixed(1)} / ${total.toFixed(1)} s`;
    }) : true;
    run.busy = false;
    run.progress = complete ? 100 : run.progress;
    if (complete) {
      if (run.switched) run.secondDone = true;
      else run.firstDone = true;
    }
    run.notice = complete ? '' : '试播已停止；可以调整时机后重新试播这一端。';
    run.conversation.messages.push({
      kind: 'event', body, label: `同一 agent · ${nameOf(body)}`,
      text: timed ? `${complete ? '已完成屏幕试播' : '屏幕试播已停止'}：${bodySummary(run.design, body)}` : '已展示空间 / 接触 / 外观说明（未播放动作）',
      intent: run.design.brief, designId: run.design.id, triggerText: trigger?.text || '',
      ownerIds: run.ownerIds, mode: 'screen_rehearsal', status: complete ? 'completed' : 'stopped', hardwareExecuted: false, at: now()
    });
    persist();
    if (rehearsal === run && $('modal').open) {
      renderRehearsal();
      renderRehearsalChat();
    }
  }

  function renderPalette(){$('chooseMini').classList.toggle('active',activeBody==='mini');$('chooseGo2').classList.toggle('active',activeBody==='go2');$('showPresets').classList.toggle('active',assetMode==='presets');$('showCustoms').classList.toggle('active',assetMode==='customs');const assets=assetMode==='presets'?catalog[activeBody]:state.segments.filter(s=>s.body===activeBody&&s.ownerIds.some(id=>state.profile.includes(id)));$('assetList').innerHTML=assets.length?assets.map(a=>`<button class="asset" data-asset="${esc(a.id)}" data-body="${activeBody}" aria-label="${assetMode==='presets'?'调整预设':'编辑自定义'}：${esc(a.label||a.name)}"><span class="asset-symbol">${icon(a.symbol||'wave')}</span><span><strong>${esc(a.label||a.name)}</strong><small>${assetMode==='presets'?'速度 · 幅度 · 重复':a.frames.length+' 个姿态 · '+a.ownerIds.join(' + ')}</small></span><span class="asset-plus">↗</span></button>`).join(''):'<p class="asset-custom-empty">把你的第一个动作想法<br>做成一个可复用的段落。</p>';$('assetList').querySelectorAll('[data-asset]').forEach(b=>b.onclick=()=>requireIds(()=>{if(assetMode==='presets')openParameters(makeMotion(activeBody,b.dataset.asset));else openCustom(state.segments.find(s=>s.id===b.dataset.asset));}));}
  function renderEditors(){const d=draft();$('bodyEditors').innerHTML=['mini','go2'].map(body=>{const t=schedule(d,body),scale=55,width=Math.max(t.total*scale+90,390),motions=t.motions.length?t.motions.map(m=>`<button class="clip ${m.kind==='wait'?'wait':m.kind==='custom'?'custom':''}" draggable="true" data-clip="${m.id}" data-body="${body}" data-kind="motions" data-x="${m.start*scale}" data-width="${Math.max(8,duration(m)*scale-2)}" aria-label="编辑${nameOf(body)}片段：${esc(m.label)}" title="${esc(m.label)} · ${duration(m).toFixed(1)}秒"><strong>${esc(m.label)}</strong><small>${m.kind==='wait'?m.seconds+' s':m.speed+'× · '+Math.round(m.amplitude*100)+'% · '+m.repeat+'次'}</small></button>`).join(''):`<button class="empty-track" data-empty="${body}"><span>＋</span>添加一个预设或自定义动作段落</button>`;return `<section class="body-editor ${body} ${activeBody===body?'selected-body':''}" aria-label="${nameOf(body)} 时间线"><div class="body-header"><div class="robot-avatar" data-pose-body="${body}">${robotSVG(body)}</div><div class="body-title"><h3>${nameOf(body)}</h3><p>${body==='mini'?'头部与触角':'身体姿态与运动'}</p></div><div class="body-header-actions"><button class="edit-body ${activeBody===body?'active':''}" data-edit-body="${body}">${activeBody===body?'正在编辑':'编辑这一端'}</button><button class="play-body" data-preview="${body}" aria-label="预览${nameOf(body)}时间线">${icon('play')}预览</button></div></div><div class="tracks"><div class="track-inner" data-track-width="${width}"><div class="ruler">${Array.from({length:Math.floor(Math.max(6,t.total)/2)+1},(_,i)=>`<span data-x="${i*110}">${i*2}s</span>`).join('')}</div><div class="track-row"><span class="track-label">动作</span><div class="track-lane" data-kind="motion" data-lane="${body}">${motions}</div></div><div class="track-row"><span class="track-label">声音</span><div class="track-lane" data-kind="sound">${t.sounds.length?t.sounds.map(s=>`<button class="clip sound" data-clip="${s.id}" data-body="${body}" data-kind="sounds" data-x="${s.start*scale}" data-width="85" aria-label="编辑${nameOf(body)}声音：${esc(s.label)}"><strong>♪ ${esc(s.label)}</strong></button>`).join(''):'<span class="sound-empty">可选 · 添加非语言声音</span>'}</div></div></div></div><div class="body-context"><label for="notes-${body}">空间 / 接触 / 外观<span>可选说明</span></label><textarea id="notes-${body}" data-body-notes="${body}" aria-label="${nameOf(body)} 空间接触外观说明" aria-describedby="notes-hint-${body}" rows="2" maxlength="600" placeholder="${body==='mini'?'例如：放在桌边，朝向使用者；回应时允许轻触头部。':'例如：站在使用者侧前方，保持一臂距离；无需接触。'}">${esc(d.bodies[body].notes)}</textarea><small id="notes-hint-${body}">记录位置、朝向、距离、接触条件或外观设想。</small></div><p class="timeline-total">${t.motions.length} 个段落 · ${t.total.toFixed(1)} s 预览时长</p></section>`;}).join('');
    document.querySelectorAll('[data-body-notes]').forEach(input=>input.oninput=()=>{draft().bodies[input.dataset.bodyNotes].notes=input.value;touch();});
    document.querySelectorAll('[data-x]').forEach(e=>e.style.left=e.dataset.x+'px');document.querySelectorAll('[data-width]').forEach(e=>e.style.width=e.dataset.width+'px');document.querySelectorAll('[data-track-width]').forEach(e=>e.style.minWidth=e.dataset.trackWidth+'px');
    document.querySelectorAll('[data-edit-body],[data-empty]').forEach(b=>b.onclick=()=>{activeBody=b.dataset.editBody||b.dataset.empty;renderPalette();renderEditors();});document.querySelectorAll('[data-preview]').forEach(b=>b.onclick=()=>previewDesign(draft(),[b.dataset.preview]));
    document.querySelectorAll('[data-clip]').forEach(b=>{b.onclick=()=>{const kind=b.dataset.kind,body=b.dataset.body,block=draft().bodies[body][kind].find(c=>c.id===b.dataset.clip);if(kind==='sounds')openSoundTiming(body,block);else if(block.kind==='wait')openWait(body,block);else openParameters(block,body);};b.ondragstart=e=>{stopPlayback(false);e.dataTransfer.setData('text/plain',JSON.stringify({body:b.dataset.body,id:b.dataset.clip}));b.classList.add('dragging');};b.ondragend=()=>b.classList.remove('dragging');});
    document.querySelectorAll('[data-lane]').forEach(lane=>{lane.ondragover=e=>{e.preventDefault();lane.classList.add('drag-over');};lane.ondragleave=()=>lane.classList.remove('drag-over');lane.ondrop=e=>{e.preventDefault();lane.classList.remove('drag-over');try{const data=JSON.parse(e.dataTransfer.getData('text/plain'));if(data.body!==lane.dataset.lane)return toast('请选择对应身体的动作段落');const list=draft().bodies[data.body].motions,from=list.findIndex(c=>c.id===data.id),target=e.target.closest('[data-clip]'),to=target?list.findIndex(c=>c.id===target.dataset.clip):list.length-1;if(from<0||to<0)return;const [item]=list.splice(from,1);list.splice(to,0,item);touch();renderEditors();}catch{}};});
  }
  function renderCompose(){$('designBrief').value=draft().brief;$('draftName').textContent=draft().name||'未命名方案';renderPalette();renderEditors();}
  function rangeControl(id,label,value,min,max,step,suffix){return `<label class="slider-field" for="${id}"><div><span>${label}</span><output id="${id}-value">${value}${suffix}</output></div><input id="${id}" type="range" min="${min}" max="${max}" step="${step}" value="${value}"><span class="slider-limits"><span>${min}${suffix}</span><span>${max}${suffix}</span></span></label>`;}
  function openParameters(original,existingBody){const b=clone(original),body=existingBody||b.body,index=existingBody?draft().bodies[body].motions.findIndex(m=>m.id===b.id):-1;openModal(`${nameOf(body)} · ${b.label}`,'MOVEMENT SETTINGS',`<div class="parameter-editor"><div class="parameter-stage" id="parameterRobot" data-pose-body="${body}">${robotSVG(body)}<button class="btn" id="previewParameter">${icon('play')}预览这个段落</button><p>动作与参数的屏幕示意</p></div><div class="parameter-controls">${rangeControl('speed','动作速度',b.speed,.5,2,.05,'×')}${rangeControl('amplitude','动作幅度',Math.round(b.amplitude*100),25,150,5,'%')}${rangeControl('repeat','重复次数',b.repeat,1,4,1,'次')}<p class="clip-duration" id="parameterDuration"></p></div></div><p class="preset-note">速度改变段落时长，幅度围绕中立姿态缩放。当前为屏幕示意，实际运动效果将在机器人接入后确认。</p>${existingBody?`<div class="inspector-actions"><button class="btn" id="moveEarlier" ${index===0?'disabled':''}>← 前移</button><button class="btn" id="moveLater" ${index===draft().bodies[body].motions.length-1?'disabled':''}>后移 →</button><button class="btn" id="copyBlock">复制</button><button class="btn delete" id="deleteBlock">删除</button></div>`:''}<div class="modal-actions"><div>${b.kind==='custom'?'<button class="btn" id="editCustomFrames">编辑姿态关键帧</button>':''}</div><button id="applyParameters" class="btn primary">${existingBody?'应用修改':'添加到 '+nameOf(body)+' 时间线'}</button></div>`,true);
    const update=()=>{stopPlayback(false);b.speed=Number($('speed').value);b.amplitude=Number($('amplitude').value)/100;b.repeat=Number($('repeat').value);$('speed-value').textContent=b.speed.toFixed(2).replace(/0$/,'')+'×';$('amplitude-value').textContent=Math.round(b.amplitude*100)+'%';$('repeat-value').textContent=b.repeat+'次';$('parameterDuration').textContent=`段落预览时长 ${duration(b).toFixed(2)} 秒`;applyPose($('parameterRobot'),body,poseAt(b,baseDuration(b)/(b.speed*4)));};['speed','amplitude','repeat'].forEach(id=>$(id).oninput=update);update();
    $('previewParameter').onclick=async()=>{stopPlayback(false);await animate(duration(b),t=>applyPose($('parameterRobot'),body,poseAt(b,t)));applyPose($('parameterRobot'),body,zero);};
    const apply=()=>{if(existingBody)draft().bodies[body].motions[index]=clone(b);else{if(draft().bodies[body].motions.length>=24)return toast('请先整理时间线，最多 24 个段落');b.ownerIds=[...state.profile];draft().bodies[body].motions.push(clone(b));}touch();closeModal();renderCompose();};$('applyParameters').onclick=apply;
    if(b.kind==='custom')$('editCustomFrames').onclick=()=>openCustom(b.segment,existingBody?{body,id:b.id}:null);
    if(existingBody){const list=draft().bodies[body].motions;for(const [id,delta] of [['moveEarlier',-1],['moveLater',1]])$(id).onclick=()=>{list[index]=clone(b);[list[index],list[index+delta]]=[list[index+delta],list[index]];touch();closeModal();renderEditors();};$('copyBlock').onclick=()=>{if(list.length>=24)return toast('时间线最多 24 个段落');list.splice(index+1,0,{...clone(b),id:uid()});touch();closeModal();renderEditors();};$('deleteBlock').onclick=()=>{list.splice(index,1);touch();closeModal();renderEditors();};}
  }
  function openWait(body,block){const existing=!!block,b=block?clone(block):makeWait(1);openModal(nameOf(body)+' · 停顿','PAUSE',`<label class="modal-form" for="waitSeconds">停顿时长（秒）<input id="waitSeconds" type="number" min="0.1" max="15" step="0.1" value="${b.seconds}"></label><div class="modal-actions">${existing?'<button class="btn" id="deleteWait">删除</button>':'<span></span>'}<button class="btn primary" id="saveWait">${existing?'应用修改':'添加停顿'}</button></div>`);$('saveWait').onclick=()=>{const n=Number($('waitSeconds').value);if(!Number.isFinite(n)||n<.1||n>15)return toast('填写 0.1–15 秒');b.seconds=n;const list=draft().bodies[body].motions;if(existing)list[list.findIndex(m=>m.id===b.id)]=b;else{if(list.length>=24)return toast('时间线最多 24 个段落');list.push(b);}touch();closeModal();renderEditors();};if(existing)$('deleteWait').onclick=()=>{draft().bodies[body].motions=draft().bodies[body].motions.filter(m=>m.id!==b.id);touch();closeModal();renderEditors();};}
  function newSegment(body){const middle={...zero,pitch:body==='mini'?15:8,roll:body==='mini'?6:4};return{id:uid(),name:'我的动作段落',body,frames:[{duration:.4,pose:{...zero}},{duration:.8,pose:middle},{duration:.6,pose:{...zero}}],returnToRest:true,ownerIds:[...state.profile],createdAt:now()};}
  function openCustom(segment=null,target=null){const s=segment?clone(segment):newSegment(activeBody);customEditor={segment:s,index:1,target};if(s.frames.length===1)customEditor.index=0;openModal('直接编辑一个动作段落',nameOf(s.body).toUpperCase()+' / CUSTOM MOVEMENT',`<label class="custom-name" for="customName">段落名称<input id="customName" value="${esc(s.name)}" maxlength="60"></label><div class="pose-editor"><div class="pose-preview" id="customRobot" data-pose-body="${s.body}"><span class="pose-badge">${nameOf(s.body)} · 姿态示意</span>${robotSVG(s.body)}</div><div class="pose-controls" id="poseControls"></div></div><div class="pose-footer"><button class="btn" id="previewCustom">${icon('play')}预览整个段落</button><span class="duration-hint" id="customDuration"></span><label><input id="returnRest" type="checkbox" ${s.returnToRest?'checked':''}>结束后回到中立姿态</label></div><div class="keyframe-heading"><h3>姿态关键帧</h3><span>依次连接，组成一个动作段落</span></div><div class="keyframes" id="keyframes"></div><div class="keyframe-tools"><label for="frameDuration">到达选中姿态用时<input id="frameDuration" type="number" min="0.1" max="5" step="0.1">秒</label><button class="btn" id="frameEarlier">← 前移</button><button class="btn" id="frameLater">后移 →</button><button class="btn" id="duplicateFrame">复制姿态</button><button class="btn" id="deleteFrame">删除姿态</button></div><p class="preset-note">角度与高度用于屏幕示意，实际机器人运动范围将在接入后确认。</p><div class="modal-actions"><button id="saveSegment" class="btn">保存到段落库</button><button id="saveAndAddSegment" class="btn primary">${target?'保存并更新片段':'保存并加入时间线'}</button></div>`,true);
    $('customName').oninput=e=>s.name=e.target.value;$('returnRest').onchange=e=>{stopPlayback(false);s.returnToRest=e.target.checked;renderKeyframes();};
    $('previewCustom').onclick=async()=>{stopPlayback(false);const b={kind:'custom',segment:clone(s),speed:1,amplitude:1,repeat:1};await animate(duration(b),t=>applyPose($('customRobot'),s.body,poseAt(b,t)));if(customEditor)applyPose($('customRobot'),s.body,s.frames[customEditor.index].pose);};
    $('frameDuration').onchange=()=>{stopPlayback(false);const n=Number($('frameDuration').value);if(!Number.isFinite(n)||n<.1||n>5){$('frameDuration').value=s.frames[customEditor.index].duration;return toast('姿态过渡时间为 0.1–5 秒');}s.frames[customEditor.index].duration=n;renderKeyframes();};
    $('frameEarlier').onclick=()=>moveFrame(-1);$('frameLater').onclick=()=>moveFrame(1);$('duplicateFrame').onclick=()=>{stopPlayback(false);if(s.frames.length>=8)return toast('每个段落最多 8 个姿态');s.frames.splice(customEditor.index+1,0,clone(s.frames[customEditor.index]));customEditor.index++;renderPoseControls();renderKeyframes();};$('deleteFrame').onclick=()=>{stopPlayback(false);if(s.frames.length===1)return;s.frames.splice(customEditor.index,1);customEditor.index=Math.min(customEditor.index,s.frames.length-1);renderPoseControls();renderKeyframes();};
    $('saveSegment').onclick=()=>saveCustom(false);$('saveAndAddSegment').onclick=()=>saveCustom(true);renderPoseControls();renderKeyframes();
  }
  function renderPoseControls(){const {segment:s,index}=customEditor;const pose=s.frames[index].pose;$('poseControls').innerHTML=controls[s.body].map(([axis,label,min,max,unit])=>rangeControl('pose-'+axis,label,pose[axis]||0,min,max,1,unit)).join('');controls[s.body].forEach(([axis,label,min,max,unit])=>$('pose-'+axis).oninput=e=>{stopPlayback(false);pose[axis]=Number(e.target.value);$('pose-'+axis+'-value').textContent=pose[axis]+unit;applyPose($('customRobot'),s.body,pose);});applyPose($('customRobot'),s.body,pose);}
  function renderKeyframes(){const {segment:s,index}=customEditor;$('keyframes').innerHTML=s.frames.map((f,i)=>`<button class="keyframe ${index===i?'active':''}" data-frame="${i}"><strong>姿态 ${String(i+1).padStart(2,'0')}</strong><small>${f.duration.toFixed(1)} s</small></button>`).join('')+`<button class="keyframe-plus" id="addFrame" aria-label="添加姿态关键帧" ${s.frames.length>=8?'disabled':''}>＋</button>`;$('keyframes').querySelectorAll('[data-frame]').forEach(b=>b.onclick=()=>{stopPlayback(false);customEditor.index=Number(b.dataset.frame);renderPoseControls();renderKeyframes();});$('addFrame').onclick=()=>{stopPlayback(false);if(s.frames.length>=8)return;s.frames.push({duration:.6,pose:clone(s.frames.at(-1).pose)});customEditor.index=s.frames.length-1;renderPoseControls();renderKeyframes();};$('frameDuration').value=s.frames[index].duration;$('frameEarlier').disabled=index===0;$('frameLater').disabled=index===s.frames.length-1;$('deleteFrame').disabled=s.frames.length===1;$('duplicateFrame').disabled=s.frames.length>=8;$('customDuration').textContent=(s.frames.reduce((sum,f)=>sum+f.duration,0)+(s.returnToRest ? 0.5 : 0)).toFixed(1)+' 秒';}
  function moveFrame(delta){const {segment:s,index}=customEditor;stopPlayback(false);[s.frames[index],s.frames[index+delta]]=[s.frames[index+delta],s.frames[index]];customEditor.index+=delta;renderKeyframes();renderPoseControls();}
  function saveCustom(add){const {segment:s,target}=customEditor;if(add&&!target&&draft().bodies[s.body].motions.length>=24)return toast('时间线最多 24 个段落');if(!s.name.trim())return toast('给动作段落起个名字');s.ownerIds=[...state.profile];s.updatedAt=now();const i=state.segments.findIndex(x=>x.id===s.id);if(i>=0)state.segments[i]=clone(s);else state.segments.push(clone(s));if(add){const block={id:uid(),kind:'custom',label:s.name,body:s.body,segment:clone(s),speed:1,amplitude:1,repeat:1,ownerIds:[...state.profile]},list=draft().bodies[s.body].motions;if(target){const index=list.findIndex(b=>b.id===target.id);if(index>=0)list[index]={...list[index],label:s.name,segment:clone(s)};}else list.push(block);}activeBody=s.body;assetMode='customs';touch();closeModal();renderCompose();toast(add?'自定义段落已保存并加入时间线':'已保存到自定义段落库');}
  function showSounds(){openModal('选择一个非语言声音','SOUND',`<p class="modal-note">添加到 ${nameOf(activeBody)} 的声音轨。</p>${sounds.map(s=>`<div class="sound-option"><span>${icon('sound')}</span><div><strong>${s.label}</strong><small>${s.seconds} 秒 · 电脑合成音示意</small></div><button class="btn" data-listen="${s.id}">试听</button><button class="btn" data-add-sound="${s.id}" aria-label="添加${s.label}">＋</button></div>`).join('')}`);document.querySelectorAll('[data-listen]').forEach(b=>b.onclick=()=>tone(b.dataset.listen));document.querySelectorAll('[data-add-sound]').forEach(b=>b.onclick=()=>{const s=sounds.find(s=>s.id===b.dataset.addSound),block={id:uid(),kind:'sound',assetId:s.id,label:s.label,seconds:s.seconds,delay:0};draft().bodies[activeBody].sounds.push(block);touch();renderEditors();openSoundTiming(activeBody,block);});}
  function openSoundTiming(body,block){openModal(nameOf(body)+' · '+block.label,'SOUND TIMING',`<label class="modal-form" for="soundStart">时间线第几秒开始<input id="soundStart" type="number" min="0" max="60" step="0.1" value="${block.delay}"></label><div class="modal-actions"><button class="btn" id="removeSound">删除声音</button><button class="btn primary" id="saveSoundTiming">应用修改</button></div>`);$('saveSoundTiming').onclick=()=>{const n=Number($('soundStart').value);if(!Number.isFinite(n)||n<0||n>60||!$('soundStart').value)return toast('输入 0–60 秒');block.delay=n;touch();closeModal();renderEditors();};$('removeSound').onclick=()=>{draft().bodies[body].sounds=draft().bodies[body].sounds.filter(s=>s.id!==block.id);touch();closeModal();renderEditors();};}
  function saveDesignDialog(){requireIds(()=>{const d=draft();if(!d.brief.trim()){$('designBrief').focus();return toast('先简单写下触发或表达意图');}if(!d.bodies.mini.motions.length&&!d.bodies.mini.sounds.length&&!d.bodies.go2.motions.length&&!d.bodies.go2.sounds.length&&!d.bodies.mini.notes?.trim()&&!d.bodies.go2.notes?.trim())return toast('先编排动作、声音或填写设计说明');openModal('把这套表达放进动作库','SAVE DESIGN',`<form id="saveDesignForm" class="modal-form"><label for="savedDesignName">作品名称<input id="savedDesignName" value="${esc(d.name)}" maxlength="80" placeholder="例如：我听见啦" required></label><div class="owner-summary">参与者编号：${esc(state.profile.join(' + '))}</div><p class="modal-note">两个身体的时间线、自定义动作、参数与空间等说明会一起保存。未编排的一端会标注为待完成。</p><div class="modal-actions"><span></span><button class="btn primary" type="submit">保存作品</button></div></form>`);$('saveDesignForm').onsubmit=e=>{e.preventDefault();if(!$('savedDesignName').value.trim())return;d.name=$('savedDesignName').value.trim();d.ownerIds=[...state.profile];d.updatedAt=now();const index=state.library.findIndex(x=>x.id===d.id&&!x.isExample);if(index>=0)state.library[index]=clone(d);else state.library.push(clone(d));persist();closeModal();renderCompose();renderLibrary();showPage('library');toast('已保存作品，并记录参与者编号');};});}
  function libraryItems(){return state.library.filter(d=>(libraryFilter==='all'||libraryFilter==='examples'&&d.isExample||libraryFilter==='mine'&&!d.isExample&&d.ownerIds.some(id=>state.profile.includes(id)))&&(participantFilter==='all'||d.ownerIds.includes(participantFilter)));}
  function bodySummary(d,b){const list=d.bodies[b].motions;return list.length?list.map(m=>m.label).join(' → '):d.bodies[b].sounds.length?'声音表达':d.bodies[b].notes?.trim()?'设计说明 · 未编排动作':'待完成';}
  function renderLibrary(){const ids=[...new Set(state.library.flatMap(d=>d.ownerIds))].sort();$('participantFilter').innerHTML='<option value="all">全部编号</option>'+ids.map(id=>`<option value="${esc(id)}">${esc(id.startsWith('DEMO-')?id+'（示例）':id)}</option>`).join('');if(!ids.includes(participantFilter))participantFilter='all';$('participantFilter').value=participantFilter;[['filterAll','all'],['filterMine','mine'],['filterExamples','examples']].forEach(([id,value])=>$(id).classList.toggle('active',libraryFilter===value));const list=libraryItems();$('libraryEmpty').hidden=list.length>0;$('libraryGrid').innerHTML=list.map(d=>`<article class="library-card"><div class="library-art"><label class="library-example">${d.isExample?'EXAMPLE · 示例作品':'PARTICIPANT DESIGN'}</label>${robotSVG('mini')}<span>↔</span>${robotSVG('go2')}</div><div class="library-card-content"><div class="owner-tags">${d.ownerIds.map(id=>`<span class="owner-tag">${esc(id)}${d.isExample?' · 示例参与者':''}</span>`).join('')}</div><h2>${esc(d.name)}</h2><p>${esc(d.brief)}</p><div class="library-body-line"><span>Mini</span><p>${esc(bodySummary(d,'mini'))}</p></div><div class="library-body-line go2"><span>Go2</span><p>${esc(bodySummary(d,'go2'))}</p></div><div class="library-card-footer"><button class="btn" data-library-preview="${d.id}">${icon('play')}预览作品</button><button class="text-btn" data-library-edit="${d.id}">${d.isExample?'以此为起点':'打开编辑'} ↗</button></div></div></article>`).join('');document.querySelectorAll('[data-library-preview]').forEach(b=>b.onclick=()=>previewLibrary(b.dataset.libraryPreview));document.querySelectorAll('[data-library-edit]').forEach(b=>b.onclick=()=>requireIds(()=>{const original=state.library.find(d=>d.id===b.dataset.libraryEdit),sameOwners=!original.isExample&&[...original.ownerIds].sort().join('+')===profileKey(),next=clone(original);if(!sameOwners){next.id=uid();next.name+=' · 我的设计';next.isExample=false;next.ownerIds=[...state.profile];next.derivedFrom=original.id;}state.drafts[profileKey()]=next;persist();showPage('compose');}));}
  function contextSummary(design,body){const notes=design.bodies[body].notes;return notes?.trim()?`<div class="saved-context"><strong>空间 / 接触 / 外观</strong><p>${esc(notes)}</p></div>`:'';}
  function previewLibrary(id){const d=state.library.find(d=>d.id===id);openModal(d.name,'PARTICIPANT LIBRARY',`<div class="owner-tags">${d.ownerIds.map(x=>`<span class="owner-tag">${esc(x)}</span>`).join('')}</div><p class="modal-note">${esc(d.brief)}</p><div class="capability-grid"><div class="capability" data-pose-body="mini">${robotSVG('mini')}<h3>Mini</h3><p>${esc(bodySummary(d,'mini'))}</p>${contextSummary(d,'mini')}</div><div class="capability go2" data-pose-body="go2">${robotSVG('go2')}<h3>Go2</h3><p>${esc(bodySummary(d,'go2'))}</p>${contextSummary(d,'go2')}</div></div><p id="libraryPreviewStatus" class="modal-note">${d.isExample?'这是用于演示界面的示例作品。':'此作品保存了参与者编号和两个身体的动作配置。'}</p><div class="modal-actions"><button class="btn" id="stopLibraryPreview">停止</button><button class="btn primary" id="playLibraryPreview">${icon('play')}先后预览两个身体</button></div>`);$('playLibraryPreview').onclick=()=>previewDesign(d,['mini','go2']);$('stopLibraryPreview').onclick=()=>stopPlayback();}
  function exportDialog(){const list=libraryItems();if(!list.length)return toast('当前筛选没有作品');openModal('导出参与者动作库','EXPORT',`<p class="modal-note">当前筛选包含 ${list.length} 条作品，均保留参与者编号。示例作品会单独标记。</p><div class="export-options"><button class="export-option" id="exportJson"><span>JSON</span><div><strong>完整动作配置</strong><small>参与者编号、双身体时间线、自定义姿态与参数</small></div></button><button class="export-option" id="exportCsv"><span>CSV</span><div><strong>动作库简表</strong><small>参与者编号、作品名称、意图与两个身体的动作</small></div></button></div>`);$('exportJson').onclick=()=>download(JSON.stringify({schema:'participant-motion-library/1.0',exportedAt:now(),frontendOnly:true,hardwareExecuted:false,designs:clone(list)},null,2),'participant-motion-library.json','application/json');$('exportCsv').onclick=()=>{const safe=v=>{let x=String(v??'');if(/^\s*[=+@\-\t\r]/.test(x))x="'"+x;return '"'+x.replaceAll('"','""')+'"';};const detail=(d,b)=>d.bodies[b].motions.map(m=>m.kind==='wait'?'停顿 '+m.seconds+'s':`${m.label} / 速度 ${m.speed}× / 幅度 ${Math.round(m.amplitude*100)}% / ${m.repeat}次`).join(' → ')+(d.bodies[b].sounds.length?'；声音：'+d.bodies[b].sounds.map(x=>x.label+' @ '+x.delay+'s').join('、'):'');const rows=[['参与者编号','作品ID','作品名称','触发或表达意图','Mini','Go2','Mini 空间/接触/外观','Go2 空间/接触/外观','是否示例','状态'],...list.map(d=>[d.ownerIds.join('; '),d.id,d.name,d.brief,detail(d,'mini'),detail(d,'go2'),d.bodies.mini.notes||'',d.bodies.go2.notes||'',d.isExample?'是':'否','前端设计 / 未实机验证'])];download('\uFEFF'+rows.map(r=>r.map(safe).join(',')).join('\r\n'),'participant-motion-library.csv','text/csv;charset=utf-8');};}
  function download(text,name,type){const a=document.createElement('a'),url=URL.createObjectURL(new Blob([text],{type}));a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1500);}
  function capabilities(){openModal('两种身体，各自的表达方式','ROBOT CAPABILITIES',`<div class="capability-grid"><section class="capability">${robotSVG('mini')}<h3>Mini</h3><ul><li>预设：点头、歪头、摆动、舞动。</li><li>自定义：头部俯仰、转向、侧倾，左右触角。</li><li>段落：调整速度、幅度与重复次数。</li></ul></section><section class="capability go2">${robotSVG('go2')}<h3>Go2</h3><ul><li>沿用当前工作台的七项动作预设。</li><li>自定义：身体俯仰、侧倾、转向与高度。</li><li>段落：调整速度、幅度与重复次数。</li></ul></section></div><p class="modal-note">本页描述前端编辑范围。姿态、预设调速与幅度缩放均为示意；后续需按各身体实际接口与限位接入。此 Demo 不连接机器人。</p>`);}
  function help(){openModal('三个页面，一起完成一个想法','QUICK START',`<ol class="help-steps"><li><strong>填写编号。</strong> 顶部可填 1–2 个参与者编号，作品自动关联。</li><li><strong>体验接续。</strong> 和 Mini 交流，再切换到 Go2；示例对话保留在同一处。</li><li><strong>编排设计。</strong> 写一句触发或意图。修改预设，或编辑自定义姿态关键帧，再添加到时间线。通过「放回对话中试播」在共享对话里手动触发表达，再换身体继续交流。</li><li><strong>保存作品。</strong> 动作库按参与者筛选，可预览、继续编辑和导出。</li></ol><p class="modal-note">Esc 关闭窗口并停止预览。草稿保存在当前浏览器中。</p>`);}
  document.querySelectorAll('[data-icon]').forEach(el=>el.innerHTML=icon(el.dataset.icon));$('sidebarRobots').innerHTML=robotSVG('mini')+'<span>↔</span>'+robotSVG('go2');
  document.querySelectorAll('[data-page],[data-goto]').forEach(b=>b.onclick=()=>showPage(b.dataset.page||b.dataset.goto));
  $('participantButton').onclick=()=>profileDialog();$('capabilitiesButton').onclick=$('capabilitiesQuick').onclick=capabilities;$('helpButton').onclick=help;
  document.querySelectorAll('[data-experience-body]').forEach(b=>b.onclick=()=>switchExperience(b.dataset.experienceBody));$('chatForm').onsubmit=e=>{e.preventDefault();const text=$('chatInput').value.trim();if(text){sendChat(text);$('chatInput').value='';}};
  $('loadConversation').onclick=()=>{const x=experience();x.body='mini';x.messages.push({kind:'event',text:'示例接续开始',at:now()});sendChat('我在剪一部短片，还在考虑片头的节奏。');switchExperience('go2');};
  $('designBrief').oninput=e=>{draft().brief=e.target.value;touch();};document.querySelectorAll('[data-palette-body]').forEach(b=>b.onclick=()=>{activeBody=b.dataset.paletteBody;renderPalette();renderEditors();});$('showPresets').onclick=()=>{assetMode='presets';renderPalette();};$('showCustoms').onclick=()=>{assetMode='customs';renderPalette();};
  $('createCustomButton').onclick=()=>requireIds(()=>openCustom());$('addPauseButton').onclick=()=>requireIds(()=>openWait(activeBody));$('addSoundButton').onclick=()=>requireIds(showSounds);
  $('newDesignButton').onclick=()=>requireIds(()=>{const d=draft();if(hasContent(d)){openModal('开始一个新方案','NEW DESIGN','<p class="modal-note">当前草稿尚未保存到动作库的修改会被替换。可以先保存作品，再新建方案。</p><div class="modal-actions"><button class="btn" id="keepDraft">继续当前方案</button><button class="btn primary" id="confirmNewDraft">新建空白方案</button></div>');$('keepDraft').onclick=closeModal;$('confirmNewDraft').onclick=()=>{state.drafts[profileKey()]={...newDraft(),ownerIds:[...state.profile]};persist();closeModal();renderCompose();};}else{state.drafts[profileKey()]={...newDraft(),ownerIds:[...state.profile]};persist();renderCompose();}});
  $('rehearseInConversation').onclick=openRehearsal;
  $('previewBoth').onclick=()=>previewDesign(draft(),['mini','go2']);$('stopButton').onclick=()=>stopPlayback();$('saveDesignButton').onclick=saveDesignDialog;
  [['filterAll','all'],['filterMine','mine'],['filterExamples','examples']].forEach(([id,value])=>$(id).onclick=()=>{libraryFilter=value;participantFilter='all';renderLibrary();});$('participantFilter').onchange=e=>{participantFilter=e.target.value;renderLibrary();};$('exportLibrary').onclick=exportDialog;
  $('closeModal').onclick=closeModal;$('modal').addEventListener('cancel',()=>{stopPlayback(false);customEditor=null;rehearsal=null;});document.addEventListener('keydown',e=>{if(e.key==='Escape'){stopPlayback(false);if($('modal').open)closeModal();}});window.addEventListener('pagehide',()=>{stopPlayback(false);persist();});
  renderProfile();showPage('experience');persist();
})();
