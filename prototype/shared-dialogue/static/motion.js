(() => {
  const el=id=>document.getElementById(id);
  const go2Emoji={stretch:'🙆',squat:'🏋️',bow:'🐾',heart:'🫶',sway:'〰️',twist:'💃',handshake:'👋'};
  const names={furious1:'生气',dance1:'欢快舞动',lonely1:'委屈',cheerful1:'开心',sleep1:'睡觉',head_tilt_roll:'歪头摆动',simple_nod:'点头'};
  const labels={idle:'待命',running:'运行中',completed:'本轮结束',stopped:'已停止',fault:'需要处理',awaiting_observation:'Go2 动作结果未确认'};
  let info=null,steps=[],viewBody='reachy',previousBody=null,catalogKey='',savedKey='',reading=false;
  const selected={reachy:'',go2:''},linked={reachy:'',go2:''};
  const current=()=>typeof state==='undefined'?null:state;
  async function send(action,extra={}) {return (await api('motion',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,...extra})})).json();}
  function report(error){el('motion_status').textContent=error.message;notice(error.message,true);}
  async function perform(action,extra={}){try{const result=await send(action,extra);await refreshMotion();return result;}catch(error){report(error);return null;}}
  function go2Preset(id){return info?.go2_presets.find(p=>p.id===id);}
  function presetLabel(body,id){return body==='reachy'?(names[id]||id):(go2Preset(id)?.label||id);}
  const isGo2Step=step=>step.type==='go2_move'||(step.type==='move_say'&&step.body==='go2');
  function selectPreset(body,id){
    selected[body]=id;
    if(body==='reachy'||go2Preset(id)?.api_id)linked[body]=id;
    if(body==='go2'&&info?.go2_armed&&info.go2_arm_preset!==id)perform('go2_arm',{enabled:false});
    updateControls();
  }
  function setTab(body){viewBody=body;el('mini_catalog').hidden=body!=='reachy';el('go2_catalog').hidden=body!=='go2';el('catalog_mini').classList.toggle('active',body==='reachy');el('catalog_go2').classList.toggle('active',body==='go2');updateControls();}
  const isSim=(s,body)=>s?.body_modes?s.body_modes[body]==='preview':!!s?.simulation;
  function updateDialogue(){
    const s=current();if(!s||!info)return;
    const body=s.body||'reachy',list=body==='reachy'?info.presets:info.go2_presets;
    const signature=body+JSON.stringify(list.map(p=>[p.id,p.api_id]));
    if(el('dialogue_preset').dataset.signature!==signature){
      el('dialogue_preset').replaceChildren(new Option('仅语音 · 不带动作',''),...list.map(p=>{
        const unavailable=body==='go2'&&!p.api_id;
        const option=new Option(presetLabel(body,p.id)+(unavailable?' · 未接入':''),p.id);
        option.disabled=unavailable;
        return option;
      }));el('dialogue_preset').dataset.signature=signature;
    }
    el('dialogue_preset').value=linked[body];
    const preset=linked[body],armed=isSim(s,body)||info.auto_permit||(body==='reachy'?info.armed:info.go2_armed&&info.go2_arm_preset===preset);
    el('dialogue_link_hint').textContent=!el('dialogue_link').checked||!preset?'本次只播放语音；动作区仍可独立操作。':(armed?'真实回复开始播放后，联动 '+presetLabel(body,preset)+'。':'已选择 '+presetLabel(body,preset)+'；机身模式请先在动作区允许本轮动作。');
  }
  function updateControls(){
    const s=current();if(!info||!s)return;
    const busy=info.busy||info.uncertain||info.go2_waiting;
    for(const button of document.querySelectorAll('[data-motion-body]'))button.classList.toggle('selected',selected[button.dataset.motionBody]===button.dataset.preset);
    el('motion_arm').checked=info.armed||info.auto_permit;
    el('go2_arm').checked=info.go2_armed;el('go2_arm').disabled=info.busy||info.go2_waiting||!go2Preset(selected.go2)?.api_id;
    const needsGo2Recovery=!info.busy&&info.go2_waiting;
    el('go2_recovery').hidden=!needsGo2Recovery;
    el('go2_confirm').disabled=!needsGo2Recovery;
    el('go2_unobserved').disabled=!needsGo2Recovery;
    const picked=selected[viewBody];
    const armed=isSim(s,viewBody)||info.auto_permit||(viewBody==='reachy'?info.armed:info.go2_armed&&info.go2_arm_preset===picked);
    const locked=!!el('motion_control_woz')&&info.control!=='woz';  // panel only: Agent holds the gestures
    el('motion_play').disabled=locked||busy||!picked||s.body!==viewBody||!armed||(viewBody==='go2'&&!go2Preset(picked)?.api_id);
    el('selected_motion').textContent=picked?(viewBody==='reachy'?'Mini':'Go2')+' · '+presetLabel(viewBody,picked)+(s.body!==viewBody?' · 请先切换到这个身体':''):'先选择一个动作；选择本身不会运动。';
    const sequenceLocked=locked&&steps.some(step=>['move','go2_move','move_say'].includes(step.type));
    const needsManual=steps.some(step=>isGo2Step(step)&&go2Preset(step.preset)?.mapping==='pose');
    el('sequence_run').disabled=sequenceLocked||needsManual||busy||!steps.length;
    el('sequence_run').title=needsManual?'原地姿态组合请在 WoZ 人工中单独执行。':sequenceLocked?'动作由 Agent 控制：先在“动作控制”打开 WoZ 人工':'';
    updateSequenceGo2Hint(s);
    for(const id of ['step_add','sequence_save','sequence_load','sequence_pair'])el(id).disabled=info.busy;
    for(const button of el('sequence_steps').querySelectorAll('button'))button.disabled=info.busy||button.dataset.edge==='true';
    el('go2_readiness').disabled=info.busy||isSim(s,'go2')||!s.devices?.go2?.connected;
    updateDialogue();
  }
  function updateSequenceGo2Hint(s){
    const hint=el('sequence_go2_hint');
    const go2Steps=steps.filter(isGo2Step);
    if(go2Steps.some(step=>go2Preset(step.preset)?.mapping==='pose')){
      hint.hidden=false;hint.textContent='原地姿态组合请在 WoZ 人工中单独执行。';return;
    }
    hint.hidden=!go2Steps.length||isSim(s,'go2')||info.busy||info.go2_waiting;
    if(hint.hidden)return;
    if(go2Steps.length>1){hint.textContent='实机编排每轮最多执行一个 Go2 动作。';return;}
    const [step]=go2Steps;
    const preset=go2Preset(step.preset);
    const label=presetLabel('go2',step.preset);
    const path=el('motion_checks')?'动作控制 › 检查与许可':'动作控制的 Go2 清单';
    if(!preset?.api_id)hint.textContent='「'+label+'」未接入实机动作接口。';
    else if(info.auto_permit)hint.textContent='已开启自动授权，「'+label+'」执行时保留遥测站稳检查。';
    else if(info.go2_armed&&info.go2_arm_preset===step.preset)hint.textContent='已许可「'+label+'」一次。';
    else hint.textContent='实机运行前，请在“'+path+'”选中「'+label+'」并允许一次。';
  }
  function buildCatalog(){
    el('mini_presets').replaceChildren(...info.presets.map(p=>card('reachy',p,p.emoji,names[p.id],p.seconds+' 秒 · 预设')));
    el('go2_presets').replaceChildren(...info.go2_presets.map(p=>card('go2',p,go2Emoji[p.id]||'🐕',p.label,p.api_id?p.sdk:'未接入')));
    el('step_preset').replaceChildren(...info.presets.map(p=>new Option(p.emoji+' '+names[p.id],p.id)));
    el('step_go2').replaceChildren(...info.go2_presets.map(p=>{
      const manual=p.mapping==='pose';
      const option=new Option(p.label+(manual?' · 人工单独执行':p.api_id?'':' · 未接入'),p.id);
      option.disabled=manual||!p.api_id;
      return option;
    }));
  }
  function card(body,p,emoji,title,subtitle){
    const unavailable=body==='go2'&&!p.api_id;
    const button=document.createElement('button');button.className='preset'+(unavailable?' unmapped':'');button.disabled=unavailable;button.dataset.motionBody=body;button.dataset.preset=p.id;
    const icon=document.createElement('span');icon.className='emoji';icon.textContent=emoji;
    const text=document.createElement('span'),strong=document.createElement('strong'),small=document.createElement('small');strong.textContent=title;small.textContent=subtitle;text.append(strong,small);button.append(icon,text);button.title=body==='go2'?subtitle:(p.note||p.id);button.onclick=()=>selectPreset(body,p.id);return button;
  }
  function describe(step){
    if(step.type==='move')return 'Mini · '+presetLabel('reachy',step.preset);
    if(step.type==='go2_move')return 'Go2 · '+presetLabel('go2',step.preset);
    if(step.type==='wait')return '等待 '+step.seconds+' 秒';
    if(step.type==='say')return '固定语音 · '+step.text;
    if(step.type==='move_say')return (step.body==='reachy'?'Mini':'Go2')+' · '+presetLabel(step.body,step.preset)+' ＋ 语音：'+step.text;
    return '切换到 '+(step.body==='reachy'?'Mini':'Go2')+' · 保留同一记忆';
  }
  function renderSteps(){
    el('sequence_steps').replaceChildren(...steps.map((step,index)=>{
      const row=document.createElement('li'),description=document.createElement('span');description.className='step-description';description.textContent=describe(step);row.append(description);
      for(const [label,fn,edge] of [['上移',()=>{[steps[index-1],steps[index]]=[steps[index],steps[index-1]];},index===0],['下移',()=>{[steps[index+1],steps[index]]=[steps[index],steps[index+1]];},index===steps.length-1],['移除',()=>steps.splice(index,1),false]]){
        const button=document.createElement('button');button.textContent=label;button.dataset.edge=String(edge);button.disabled=edge||info?.busy;button.onclick=()=>{fn();renderSteps();updateControls();};row.append(button);
      }return row;
    }));
    if(!steps.length){const empty=document.createElement('li');empty.className='empty';empty.textContent='尚未添加步骤';el('sequence_steps').append(empty);}
  }
  async function refreshMotion(){
    if(reading)return;reading=true;
    try{
      info=await (await api('motion')).json();window.dispatchEvent(new CustomEvent('workbench:motion',{detail:info}));
      el('motion_status').textContent=(labels[info.status]||info.status)+(info.step?' · 第 '+info.step+' 步':'')+(info.error?' · '+info.error:'');
      const sequenceStatus=el('sequence_status');
      sequenceStatus.hidden=info.kind!=='sequence'||info.status==='idle';
      if(!sequenceStatus.hidden){
        const summary=info.status==='completed'?'编排已完成':'编排'+(labels[info.status]||info.status);
        const status=info.go2_waiting&&!info.busy
          ?(info.error||'Go2 后续步骤已停止')+'。请到“动作控制”检查本次动作结果。'
          :summary+(info.step?' · 第 '+info.step+' 步':'')+(info.error?' · '+info.error:'');
        if(sequenceStatus.textContent!==status)sequenceStatus.textContent=status;
      }
      const key=JSON.stringify([info.presets,info.go2_presets]);if(key!==catalogKey){catalogKey=key;buildCatalog();}
      const saved=JSON.stringify(info.sequences);if(saved!==savedKey){const previous=el('sequence_saved').value;el('sequence_saved').replaceChildren(new Option('选择已保存片段',''),...Object.keys(info.sequences).map(n=>new Option(n,n)));el('sequence_saved').value=previous;savedKey=saved;}
      const body=current()?.body;if(body&&body!==previousBody){previousBody=body;setTab(body);}
      updateControls();
    }catch(error){report(error);}finally{reading=false;}
  }
  el('catalog_mini').onclick=()=>setTab('reachy');el('catalog_go2').onclick=()=>setTab('go2');
  el('motion_arm').onchange=()=>perform('arm',{enabled:el('motion_arm').checked});
  el('go2_arm').onchange=()=>perform('go2_arm',{enabled:el('go2_arm').checked,preset:selected.go2});
  el('motion_play').onclick=()=>perform(viewBody==='reachy'?'play':'go2_play',{preset:selected[viewBody]});
  el('motion_stop').onclick=()=>perform('stop');
  el('motion_reconcile').onclick=()=>perform('reconcile');
  el('go2_confirm').onclick=()=>perform('go2_confirm',{observed:true});
  el('go2_unobserved').onclick=()=>perform('go2_clear_unobserved',{not_observed:true});
  el('go2_readiness').onclick=async()=>{const result=await perform('go2_readiness');if(result)el('readiness_result').textContent='已读到机身高度 '+Math.round(result.standing.body_height*100)+' cm。本次运动指令 0 条。';};
  el('dialogue_link').onchange=updateDialogue;
  el('dialogue_preset').onchange=()=>{const body=current()?.body;if(body){linked[body]=el('dialogue_preset').value;if(linked[body])selected[body]=linked[body];}updateControls();};
  el('step_type').onchange=()=>{
    const kind=el('step_type').value;
    el('step_preset_label').hidden=!['move','mini_say'].includes(kind);el('step_go2_label').hidden=!['go2_move','go2_say'].includes(kind);el('step_seconds_label').hidden=kind!=='wait';el('step_text_label').hidden=!['say','mini_say','go2_say'].includes(kind);el('step_body_label').hidden=kind!=='switch';
  };
  el('step_add').onclick=()=>{
    if(steps.length>=30)return report(new Error('一个片段最多 30 步'));
    const kind=el('step_type').value,text=el('step_text').value.trim();
    if(['say','mini_say','go2_say'].includes(kind)&&!text)return report(new Error('请填写这一步的固定语音'));
    const step=kind==='mini_say'||kind==='go2_say'?{type:'move_say',body:kind==='mini_say'?'reachy':'go2',preset:kind==='mini_say'?el('step_preset').value:el('step_go2').value,text}:kind==='move'?{type:'move',preset:el('step_preset').value}:kind==='go2_move'?{type:'go2_move',preset:el('step_go2').value}:kind==='wait'?{type:'wait',seconds:Number(el('step_seconds').value)}:kind==='say'?{type:'say',text}:{type:'switch',body:el('step_body').value};
    steps.push(step);renderSteps();updateControls();
  };
  el('sequence_pair').onclick=()=>{
    const dog=go2Preset(selected.go2);
    steps=[{type:'move',preset:selected.reachy||'simple_nod'},{type:'wait',seconds:.6},{type:'switch',body:'go2'},{type:'go2_move',preset:dog?.mapping==='official'?dog.id:'stretch'}];
    el('sequence_name').value='准备活动 · 两身体接续草案';renderSteps();updateControls();
  };
  el('sequence_save').onclick=()=>perform('save',{name:el('sequence_name').value.trim(),steps});
  el('sequence_load').onclick=()=>{const name=el('sequence_saved').value;if(!info?.busy&&info?.sequences[name]){steps=structuredClone(info.sequences[name]);el('sequence_name').value=name;renderSteps();updateControls();}};
  el('sequence_run').onclick=()=>perform('run',{steps});
  window.MotionUI={
    payload(body=current()?.body){
      if(el('panel_chat')?.dataset.voice==='live')return {};
      return el('dialogue_link').checked&&linked[body]?{motion_preset:linked[body]}:{};
    },
    updateState:updateControls
  };
  refreshMotion();setInterval(refreshMotion,700);
})();
