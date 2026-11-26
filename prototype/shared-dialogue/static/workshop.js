"use strict";
const $ = id => document.getElementById(id);
// In-page confirm / text dialogs. Some embedded browsers (the Claude app's browser pane, some
// kiosk set-ups) block window.confirm / window.prompt and silently answer "cancel".
function askDialog({ message, input = null, okLabel = '确定', cancelLabel = '取消', danger = false }) {
  return new Promise(resolve => {
    const dialog = document.createElement('dialog'), form = document.createElement('form');
    dialog.className = 'studio-dialog ask-dialog';
    form.method = 'dialog';
    const text = document.createElement('p');
    text.className = 'ask-message'; text.textContent = message;
    form.append(text);
    let field = null;
    if (input) {
      field = document.createElement('textarea');
      field.rows = 2; field.maxLength = input.maxLength || 500;
      field.value = input.value || ''; field.placeholder = input.placeholder || '';
      field.setAttribute('aria-label', message);
      form.append(field);
    }
    const row = document.createElement('div'), cancel = document.createElement('button'), ok = document.createElement('button');
    row.className = 'row dialog-actions';
    cancel.type = 'button'; cancel.className = 'soft'; cancel.textContent = cancelLabel;
    ok.type = 'submit'; ok.className = danger ? 'danger' : 'primary'; ok.textContent = okLabel;
    row.append(cancel, ok); form.append(row); dialog.append(form); document.body.append(dialog);
    let answer = null;
    const accept = () => { answer = field ? field.value : true; dialog.close(); };
    cancel.onclick = () => dialog.close();
    form.onsubmit = event => { event.preventDefault(); accept(); };
    // Enter accepts, as in a native dialog; Shift+Enter adds a line; never while an IME is composing.
    field?.addEventListener('keydown', event => {
      if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.keyCode !== 229) { event.preventDefault(); accept(); }
    });
    dialog.addEventListener('close', () => { dialog.remove(); resolve(answer ?? (field ? null : false)); }, { once: true });
    dialog.showModal();
    if (field) { field.focus(); field.select(); } else (danger ? cancel : ok).focus();
  });
}
const askConfirm = (message, options = {}) => askDialog({ message, ...options });
const askText = (message, value = '', options = {}) => askDialog({ message, ...options, input: { value, ...(options.input || {}) } });
// The access token arrives once in the launch URL (#…). Keep it for this origin so a reload,
// or a second tab of the same address still works; a new launch replaces it.
const storedToken = () => { for (const store of [sessionStorage, localStorage]) { try { const v = store.getItem("workshopToken"); if (v) return v; } catch {} } return ""; };
const lanOpen = document.documentElement.dataset.lanOpen === "true";
const token = lanOpen ? "" : location.hash.slice(1) || storedToken();
const authHeaders = token ? {"X-WOZ-Token":token} : {};
if (!lanOpen && location.hash) { for (const store of [sessionStorage, localStorage]) { try { store.setItem("workshopToken", token); } catch {} } history.replaceState(null,"",location.pathname); }
let outputGeneration=0, refreshSequence=0, appliedRefresh=0, devicesLoaded=false;
let state, configurationLoaded=false, displayedRevision="", audio=new Audio(), audioUrl=null, playingRequest=null, triedRequest=null;
let recorder=null, recordTimer=null;
const labels={idle:"尚未建立场次",ready:"就绪",generating:"DeepSeek 回复中",transcribing:"千问识别中",synthesizing:"生成语音",speaking:"电脑试听中",paused:"已暂停",switching:"切换中",stopping:"正在停止",fault:"需要处理",ended:"已结束"};
function notice(message,error=false){$("notice").textContent=message;$("notice").classList.toggle("error",error);}
async function api(path,options={}){
 const response=await fetch("/api/workshop/"+path,{...options,headers:{...authHeaders,...options.headers}});
 if(!lanOpen&&response.status===403)throw new Error("没有访问权限（HTTP 403）：这个页面缺少本次启动的访问令牌。请用启动窗口里打印的完整地址打开（127.0.0.1 开头、带 # 和后面那串字符），或重新双击 start-mac.command。注意 localhost 和 127.0.0.1 要分开授权。");
 if(!response.ok){let detail;try{detail=await response.json();}catch{}throw new Error(detail?.error||"操作失败（HTTP "+response.status+"）");}
 return response;
}
async function command(action,extra={}) {
 if(['input','reply','manual'].includes(action))extra={...window.MotionUI?.payload(),...extra};
 const response=await api("command",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({action,...extra})});
 return response.json();
}
function stopPlayback(){
 outputGeneration+=1;
 audio.pause();audio.removeAttribute("src");audio.load();
 if(audioUrl){URL.revokeObjectURL(audioUrl);audioUrl=null;}
 playingRequest=null;
}
async function stopRecording(discard=true){
 const capture=recorder;clearTimeout(recordTimer);
 if(!capture)return;
 $("record").textContent=discard?"开始录音":"正在收齐录音…";
 try{
  const blob=await capture.stop(discard);
  if(!blob||capture.discard||recorder!==capture||state.body_epoch!==capture.epoch)return;
  const motion=capture.motionPreset||'';
  await api("audio",{method:"POST",headers:{"Content-Type":"audio/wav","X-Body-Epoch":String(capture.epoch),...(motion?{'X-Motion-Preset':motion}:{})},body:blob});
  notice("录音已提交，正在识别并继续对话。");await refresh();
 }catch(error){if(!capture.discard)notice(error.message,true);}
 finally{if(recorder===capture){recorder=null;$("record").textContent="开始录音";}}
}
async function perform(action,extra={}){
 stopPlayback();stopRecording(true);
 try{await command(action,extra);await refresh();}
 catch(error){notice(error.message,true);}
}
const sourceLabels={keyboard:"打字输入",qwen_asr:"语音识别",model_auto:"模型回复",woz:"人工 WoZ",agent:"Agent",realtime_asr:"实时识别",realtime_omni:"实时回复"};
const deliveryLabels={received:["已记录","muted"],pending:["等待中","busy"],ready:["待播放","busy"],playing:["播放中","busy"],preview_completed:["电脑已播完","ok"],source_completed:["源端已播完","soft"],estimated_completed:["估计已播完","soft"],operator_confirmed:["现场确认听到","ok"],interrupted:["被打断","bad"],cancelled:["已取消","bad"],failed:["失败","bad"]};
function renderTurns(){
 if(document.body.dataset.ui!=="panel")return renderTurnsClassic();
 const revision=state.session_id+":"+state.revision+":"+state.turns.map(t=>t.delivery).join(",");
 if(displayedRevision===revision)return;
 displayedRevision=revision;
 const fragment=document.createDocumentFragment(),bodyName=body=>body==="go2"?"Go2":"Mini";
 const chip=(text,tone)=>{const node=document.createElement("span");node.className="chip"+(tone?" "+tone:"");node.textContent=text;return node;};
 let previousBody=null;
 state.turns.forEach((turn,index)=>{
  if(previousBody&&turn.body&&turn.body!==previousBody){const divider=document.createElement("div");divider.className="turn-divider";divider.textContent="↪ 切换到 "+bodyName(turn.body)+" · 同一份记忆";fragment.append(divider);}
  if(turn.body)previousBody=turn.body;
  const row=document.createElement("article");row.className="turn "+turn.role;row.dataset.body=turn.body||"";
  row.dataset.speaker=turn.role==="user"?"user":(turn.body||"reachy");
  if(turn.deleted||!turn.context_valid)row.classList.add("invalid");
  const avatar=document.createElement("span");avatar.className="turn-avatar";avatar.textContent=turn.role==="user"?"🙂":turn.body==="go2"?"🐕":"🤖";
  const main=document.createElement("div");main.className="turn-main";
  const meta=document.createElement("div");meta.className="turn-meta";
  meta.append(chip("#"+(index+1),"num"),chip(turn.role==="user"?"用户 → "+bodyName(turn.body):bodyName(turn.body)+" 说","who"),chip(sourceLabels[turn.source]||turn.source,"muted"));
  if(turn.role==="assistant"){const [label,tone]=deliveryLabels[turn.delivery]||[turn.delivery,"muted"];meta.append(chip(label,"status "+tone));}
  if(turn.deleted)meta.append(chip("已删除","bad"));else if(!turn.context_valid)meta.append(chip("已退出上下文","bad"));
  const text=document.createElement("p");text.className="turn-text";text.textContent=turn.deleted?"（已删除）":turn.text;
  main.append(meta,text);row.append(avatar,main);
  if(turn.role==="user"&&!turn.deleted){
   const actions=document.createElement("div");actions.className="turn-actions";
   for(const [label,remove] of [["更正",false],["删除",true]]){
    const button=document.createElement("button");button.textContent=label;
    button.addEventListener("click",async()=>{
     let value=remove?null:await askText("更正这条输入，后续模型将使用新内容：",turn.text,{okLabel:"更正"});
     if(!remove&&value===null)return;
     if(remove&&!await askConfirm("删除这条输入，并使基于它的旧回复退出有效上下文？",{okLabel:"删除",danger:true}))return;
     await perform("edit",{turn_id:turn.id,text:value});
    });actions.append(button);
   }row.append(actions);
  }
  fragment.append(row);
 });
 if(!state.turns.length){const empty=document.createElement("p");empty.className="hint turn-empty";empty.textContent="还没有对话。建立场次后，说一句或输入一句。";fragment.append(empty);}
 $("turns").replaceChildren(fragment);$("turns").scrollTop=$("turns").scrollHeight;
}
function renderTurnsClassic(){
 const revision=state.session_id+":"+state.revision+":"+state.turns.map(t=>t.delivery).join(",");
 if(displayedRevision===revision)return;
 displayedRevision=revision;
 const fragment=document.createDocumentFragment();
 for(const turn of state.turns){
  const box=document.createElement("div");box.className="turn "+turn.role;box.dataset.body=turn.body||"";
  if(turn.deleted||!turn.context_valid)box.classList.add("invalid");
  const meta=document.createElement("small");meta.textContent=(turn.role==="user"?"用户":"伙伴")+" · "+(turn.body==="reachy"?"Reachy":"Go2")+" · "+turn.source+" · "+turn.delivery;
  const text=document.createElement("div");text.textContent=turn.deleted?"已删除":turn.text;
  box.append(meta,text);
  if(turn.role==="user"&&!turn.deleted){
   for(const [label,remove] of [["更正",false],["删除",true]]){
    const button=document.createElement("button");button.textContent=label;
    button.addEventListener("click",async()=>{
     let value=remove?null:await askText("更正这条输入，后续模型将使用新内容：",turn.text,{okLabel:"更正"});
     if(!remove&&value===null)return;
     if(remove&&!await askConfirm("删除这条输入，并使基于它的旧回复退出有效上下文？",{okLabel:"删除",danger:true}))return;
     await perform("edit",{turn_id:turn.id,text:value});
    });box.append(button);
   }
  }fragment.append(box);
 }
 $("turns").replaceChildren(fragment);$("turns").scrollTop=$("turns").scrollHeight;
}
async function playCurrent(){
 const item=state?.audio;if(!item||!state.simulation)return;
 const expected=item.request_id, epoch=item.epoch;
 stopPlayback();const generation=outputGeneration;
 try{
  const response=await api("audio/"+encodeURIComponent(expected));
  const blob=await response.blob();
  if(generation!==outputGeneration||!state.audio||state.audio.request_id!==expected||state.body_epoch!==epoch)return;
  audioUrl=URL.createObjectURL(blob);audio.src=audioUrl;playingRequest=expected;
  await audio.play();
  await command("playback",{request_id:expected,phase:"started"});
  $("play").hidden=true;
 }catch(error){notice("自动试听未开始，可点击“播放当前回复”。"+error.message,true);$("play").hidden=false;}
}
audio.addEventListener("ended",()=>{
 const request=playingRequest;playingRequest=null;
 if(request)command("playback",{request_id:request,phase:"completed"}).catch(error=>notice(error.message,true));
});
audio.addEventListener("error",()=>{
 const request=playingRequest;playingRequest=null;
 if(request)command("playback",{request_id:request,phase:"interrupted"}).catch(()=>{});
});
async function refresh(){
 const sequence=++refreshSequence, response=await api("state"), next=await response.json();
 if(sequence<appliedRefresh)return;appliedRefresh=sequence;
 if(state&&next.body_epoch!==state.body_epoch){stopPlayback();stopRecording(true);}
 state=next;window.MotionUI?.updateState();window.workbenchState=state;window.dispatchEvent(new CustomEvent("workbench:state",{detail:state}));$("body").textContent=state.body_label;$("state").textContent=state.state==="speaking"&&!state.simulation?"机身播放中":labels[state.state]||state.state;
 $("session").textContent="场次 "+state.session_id.slice(0,10)+" · 记忆版本 "+state.revision;
 const realtime=$("panel_chat")?.dataset.voice==="live"&&state.mode==="model_auto";
 $("mode").textContent=realtime?"实时通话：百炼 Qwen-Omni":state.mode==="model_auto"?"正常模式：千问识别 → 共享记忆 → DeepSeek → "+state.voice_profile.label:"当前为 WoZ 人工接管，模型不会自动生成回复";
 $("manual_area").hidden=state.mode!=="woz";
 const defaultRtVoice=/^qwen3\.[58]/i.test(state.providers.realtime_model||"")?"Tina":"Cherry";
 $("voice").textContent=realtime?"实时声线："+(state.providers.realtime_voice||"默认 · "+defaultRtVoice):"统一声线："+state.voice_profile.label;
 $("configured").textContent="DeepSeek："+(state.providers.deepseek_configured?"密钥已配置":"待配置")+"；千问："+(state.providers.qwen_configured?"密钥已配置":"待配置");
 if(!configurationLoaded){
  for(const name of ["deepseek_url","deepseek_model","qwen_url","qwen_model","tts_engine","qwen_tts_url","qwen_tts_model","qwen_tts_voice","realtime_url","realtime_model","realtime_voice"]){
   const field=$(name);if(!field)continue;
   const value=state.providers[name]||"";
   if(field.tagName==="SELECT"&&value&&![...field.options].some(o=>o.value===value))field.append(new Option("自定义音色 · "+value,value));
   field.value=value;
  }
  configurationLoaded=true;
 }
 if(!devicesLoaded&&state.devices.reachy&&state.devices.go2){
  $("reachy_url").value=state.devices.reachy.config.url;
  $("reachy_audio_path").value=state.devices.reachy.config.audio_path||"usb";
  for(const name of ["network","ip","key_file"])$("go2_"+name).value=state.devices.go2.config[name]||"";
  $("go2_audio_path").value=state.devices.go2.config.audio_path||"webrtc";
  if($("go2_motion_link"))$("go2_motion_link").checked=!!state.devices.go2.config.motion_link;
  setSpeakerOptions([],state.devices.go2.config.speaker||"");syncGo2Fields();
  devicesLoaded=true;
 }
 const bodyModes=state.body_modes||{reachy:state.simulation?"preview":"hardware",go2:state.simulation?"preview":"hardware"};
 const mixedOpt=$("output_mode")?.querySelector('option[value="mixed"]');
 if(mixedOpt){
  const shortMode=m=>m==="hardware"?"实机":"模拟";
  mixedOpt.hidden=state.output_mode!=="mixed";
  mixedOpt.textContent="混合模式（Mini "+shortMode(bodyModes.reachy)+" · Go2 "+shortMode(bodyModes.go2)+"）";
 }
 if($("output_mode")&&document.activeElement!==$("output_mode"))$("output_mode").value=state.output_mode;
 for(const body of ["reachy","go2"]){
  const modeField=$(body+"_output_mode");
  if(modeField&&document.activeElement!==modeField)modeField.value=bodyModes[body];
 }
 const autoPermit=$("auto_permit_toggle");
 if(autoPermit){
  autoPermit.setAttribute("aria-pressed",String(!!state.auto_permit));
  autoPermit.textContent=state.auto_permit?"⚡ 自动授权中":"⚡ 自动授权";
 }
 const connecting=Object.values(state.devices).some(device=>device.state==="connecting");
 for(const body of ["reachy","go2"]){
  const device=state.devices[body];if(!device)continue;
  const isPreview=bodyModes[body]==="preview";
  const hwFields=$(body+"_hw_fields");
  if(hwFields)hwFields.hidden=isPreview;
  const statusEl=$(body+"_device");
  if(isPreview){
   statusEl.textContent=device.connected
    ?"电脑模拟中 · 无需连接（原真机连接仍保持，切回实机可立即使用）"
    :"电脑模拟已就绪 · 无需连接真机，声音与动画走这台电脑";
   statusEl.className="hint device-state ok";
  }else{
   const deviceLabels={disconnected:"未连接：请点击下方连接",connecting:"连接中，可点击停止取消",ready:"已连接，机身出声待现场确认",fault:"连接需要处理"};
   const linkNote=body==="go2"&&device.connected&&device.config.audio_path==="speaker"?(device.motion_link?"；声音走音箱，动作链路已连接":"；声音走音箱，未连机器狗（动作用手柄）"):"";
   statusEl.textContent=(deviceLabels[device.state]||device.state)+linkNote+(device.error?"："+device.error:"");
   statusEl.className="hint device-state"+(device.state==="fault"?" bad":device.connected?" ok":"");
  }
  $("connect_"+body).disabled=connecting||isPreview;
  for(const action of ["read_","set_"])$(action+body+"_volume").disabled=isPreview||!device.connected||(body==="go2"&&device.config.audio_path==="speaker");
  const volume=$(body+"_volume");
  if(device.volume!==null&&volume.dataset.actual!==String(device.volume)&&document.activeElement!==volume){volume.value=device.volume;volume.dataset.actual=String(device.volume);}
 }
 const modeName=m=>m==="hardware"?"机器人机身":"电脑模拟";
 $("output_description").textContent=state.output_mode==="preview"
  ?"电脑排练：共享记忆与在线模型是真实的，Reachy／Go2 为模拟身体，声音来自电脑。"
  :state.output_mode==="hardware"
  ?"机器人机身：语音只发送给当前已连接的身体。接口确认和源端结束不等于已听到，请在播完后现场确认。"
  :"混合模式：Mini（"+modeName(bodyModes.reachy)+"）、Go2（"+modeName(bodyModes.go2)+"）。实机身发往已连接设备，模拟身由电脑播放与示意。";
 renderTurns();
 $("events").replaceChildren(...state.events.slice(-12).map(event=>{const row=document.createElement("div");row.textContent=new Date(event.utc).toLocaleTimeString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})+" "+event.event+" · "+(event.body||"无当前身体");return row;}));
 $("play").hidden=!state.simulation||!state.audio;
 $("confirm_audible").hidden=state.simulation||!state.audio;
 const delivery=state.audio&&state.turns.find(turn=>turn.id===state.audio.turn_id)?.delivery;
 $("confirm_audible").disabled=!["source_completed","estimated_completed"].includes(delivery);
 if(state.error)notice(state.error+"；可重试或显式人工接管。",true);
 const permitted=!["idle","paused","fault","switching","stopping","ended"].includes(state.state)&&!!state.bodies[state.body];
 $("send").disabled=!permitted;
 $("record").disabled=!permitted||state.mode!=="model_auto"||!state.providers.qwen_configured||!state.providers.deepseek_configured||!!(recorder&&["starting","finishing"].includes(recorder.state));
 $("retry").disabled=!permitted||!state.turns.length||state.mode!=="model_auto";
 for(const body of ["reachy","go2"])$(body).disabled=["idle","switching","stopping","ended"].includes(state.state)||!state.bodies[body]||state.body===body;
 if(state.simulation&&state.audio&&state.audio.request_id!==triedRequest){
  triedRequest=state.audio.request_id;
  await playCurrent();
 }
}
$("settings").addEventListener("submit",async event=>{
 event.preventDefault();stopPlayback();stopRecording(true);
 const payload={};for(const name of ["deepseek_url","deepseek_model","qwen_url","qwen_model","deepseek_key","qwen_key","tts_engine","qwen_tts_url","qwen_tts_model","qwen_tts_voice","realtime_url","realtime_model","realtime_voice"])if($(name))payload[name]=$(name).value;
 try{await api("settings",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});$("deepseek_key").value="";$("qwen_key").value="";notice("本机配置已保存。建立场次后可以开始对话。");await refresh();}
 catch(error){notice(error.message,true);}
});
$("new").addEventListener("click",async()=>{if(state?.turns.length&&!await askConfirm("新场次会清空当前对话记忆，继续？",{okLabel:"建立新场次"}))return;perform("new",{group:$("group").value});});
$("input").addEventListener("submit",async event=>{
 event.preventDefault();const text=$("text").value.trim();if(!text)return;
 stopPlayback();stopRecording(true);
 try{await command("input",{text});$("text").value="";notice("已写入共同记忆，正在处理。");await refresh();}
 catch(error){notice(error.message,true);}
});
for(const body of ["reachy","go2"])$(body).addEventListener("click",()=>{const continued=$('handoff_continue').checked&&state.mode==="model_auto"&&state.turns.some(t=>t.role==="user"&&!t.deleted);perform("switch",{body,continue:continued,...(continued?window.MotionUI?.payload(body):{})});});
for(const [id,action] of [["stop","stop"],["pause","pause"],["takeover","takeover"],["resume","resume"],["retry","reply"]])$(id).addEventListener("click",()=>perform(action));
$("voice_stop").addEventListener('click',()=>perform('voice_stop'));
$("manual").addEventListener("click",()=>perform("manual",{text:$("manual_text").value}));
$("play").addEventListener("click",playCurrent);
$("apply_output").addEventListener("click",()=>{
 const mode=$("output_mode").value;
 if(mode==="mixed"){notice("当前是分身体混合模式；可在下方 Mini / Go2 卡片分别切换，或在这里选择全部切换。");return;}
 perform("output",{mode});
});
for(const body of ["reachy","go2"]){
 $(body+"_output_mode")?.addEventListener("change",async()=>{
  const mode=$(body+"_output_mode").value, name=body==="reachy"?"Mini":"Go2";
  await perform("output",{body,mode});
  if(!state?.error)notice("已将 "+name+" 设为"+(mode==="hardware"?"机器人机身":"电脑模拟")+"。");
 });
}
$("auto_permit_toggle")?.addEventListener("click",async()=>{
 const next=!state?.auto_permit;
 try{
  await api("motion",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({action:"auto_permit",enabled:next})});
  await refresh();
  notice(next?"已开启自动授权：Mini 与 Go2 实机动作免逐次弹窗确认（Go2 仍保留底层遥测站稳检查）。":"已关闭自动授权：恢复每次实机动作前的人工确认。");
 }catch(error){notice(error.message,true);}
});
for(const body of ["reachy","go2"]){
 $("connect_"+body).addEventListener("click",()=>perform("connect",{body,settings:body==="reachy"?{url:$("reachy_url").value,audio_path:$("reachy_audio_path").value}:{audio_path:$("go2_audio_path").value,speaker:$("go2_speaker").value,network:$("go2_network").value,ip:$("go2_ip").value,key_file:$("go2_key_file").value,motion_link:$("go2_audio_path").value==="speaker"&&!!$("go2_motion_link")?.checked}}));
 $("disconnect_"+body).addEventListener("click",()=>perform("disconnect",{body}));
 $("read_"+body+"_volume").addEventListener("click",()=>perform("volume",{body}));
 $("set_"+body+"_volume").addEventListener("click",()=>perform("volume",{body,level:Number($(body+"_volume").value)}));
}
function setSpeakerOptions(names,keep){
 const chosen=keep??$("go2_speaker").value;const list=[...names];if(chosen&&!list.includes(chosen))list.unshift(chosen);
 $("go2_speaker").replaceChildren(new Option(list.length?"选择音箱":"先读取本机输出设备",""),...list.map(name=>new Option(name,name)));
 $("go2_speaker").value=chosen||"";
}
function syncGo2Fields(){
 const speaker=$("go2_audio_path").value==="speaker",link=!speaker||!!$("go2_motion_link")?.checked;
 $("go2_speaker_fields").hidden=!speaker;$("go2_link_fields").hidden=!link;$("go2_volume_fields").hidden=speaker;
}
$("go2_audio_path").addEventListener("change",syncGo2Fields);
$("go2_motion_link")?.addEventListener("change",syncGo2Fields);
$("go2_outputs").addEventListener("click",async()=>{
 try{const data=await (await api("outputs")).json();setSpeakerOptions(data.outputs||[]);notice(data.outputs?.length?"已读取 "+data.outputs.length+" 个本机输出设备。蓝牙音箱要先在 Mac 上连好才会出现。":"没有读到输出设备。",!data.outputs?.length);}
 catch(error){notice(error.message,true);}
});
$("go2_network").addEventListener("change",()=>{
 const network=$("go2_network").value;$("go2_ip").value=network==="ap"?"192.168.12.1":network==="wired"?"192.168.123.161":"";
});
$("confirm_audible").addEventListener("click",async()=>{
 try{await command("audible",{request_id:state.audio?.request_id});await refresh();notice("已记录你的机身听音确认。");}
 catch(error){notice(error.message,true);}
});
$("devices").addEventListener("click",async()=>{
 try{
  const temporary=await navigator.mediaDevices.getUserMedia({audio:true});
  temporary.getTracks().forEach(track=>track.stop());
  const devices=await navigator.mediaDevices.enumerateDevices();
  $("microphone").replaceChildren(new Option("系统默认麦克风",""),...devices.filter(d=>d.kind==="audioinput").map(d=>new Option(d.label||"麦克风",d.deviceId)));
  notice("请选择当前使用的录音设备。");
 }catch(error){notice("麦克风未就绪："+error.message,true);}
});
$("record").addEventListener("click",async()=>{
 if(recorder&&recorder.state!=="ended"){await stopRecording(false);return;}
 try{
  stopPlayback();await command("stop");await refresh();
  const capture=new WozRecording.Capture();capture.epoch=state.body_epoch;capture.motionPreset=window.MotionUI?.payload().motion_preset;recorder=capture;
  $("record").disabled=true;$("record").textContent="正在打开麦克风…";
  if(!await capture.start($("microphone").value)||recorder!==capture)return;
  $("record").disabled=false;$("record").textContent="结束录音并提交";
  notice("正在录音；说完一句话后点击结束，最多30秒。");
  recordTimer=setTimeout(()=>stopRecording(false),30000);
 }catch(error){await stopRecording(true);notice("录音未开始："+error.message,true);}
});
$("export").addEventListener("click",async()=>{
 try{const response=await api("export"),url=URL.createObjectURL(await response.blob());const link=document.createElement("a");link.href=url;link.download="workshop-events.csv";link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
 catch(error){notice(error.message,true);}
});
window.addEventListener("beforeunload",()=>{
 stopPlayback();stopRecording(true);
 fetch("/api/workshop/command",{method:"POST",keepalive:true,headers:{...authHeaders,"Content-Type":"application/json"},body:JSON.stringify({action:"stop",page_unload:true})}).catch(()=>{});
});
async function poll(){try{await refresh();}catch(error){notice(error.message,true);}setTimeout(poll,650);}
notice("先保存本机模型配置，再建立测试场次。默认使用电脑排练；连接设备后可显式选择机器人机身。");
poll();
