"use strict";
const $ = id => document.getElementById(id);
const token = location.hash.slice(1) || sessionStorage.getItem("workshopToken") || "";
if (location.hash) { sessionStorage.setItem("workshopToken", token); history.replaceState(null,"",location.pathname); }
let outputGeneration=0, refreshSequence=0, appliedRefresh=0, devicesLoaded=false;
let state, configurationLoaded=false, displayedRevision="", audio=new Audio(), audioUrl=null, playingRequest=null, triedRequest=null;
let recorder=null, recordTimer=null;
const labels={idle:"尚未建立场次",ready:"就绪",generating:"DeepSeek 回复中",transcribing:"千问识别中",synthesizing:"生成语音",speaking:"电脑试听中",paused:"已暂停",switching:"切换中",stopping:"正在停止",fault:"需要处理",ended:"已结束"};
function notice(message,error=false){$("notice").textContent=message;$("notice").classList.toggle("error",error);}
async function api(path,options={}){
 const response=await fetch("/api/workshop/"+path,{...options,headers:{"X-WOZ-Token":token,...options.headers}});
 if(!response.ok){let detail;try{detail=await response.json();}catch{}throw new Error(detail?.error||"操作失败（HTTP "+response.status+"）");}
 return response;
}
async function command(action,extra={}) {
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
  await api("audio",{method:"POST",headers:{"Content-Type":"audio/wav","X-Body-Epoch":String(capture.epoch)},body:blob});
  notice("录音已提交，正在识别并继续对话。");await refresh();
 }catch(error){if(!capture.discard)notice(error.message,true);}
 finally{if(recorder===capture){recorder=null;$("record").textContent="开始录音";}}
}
async function perform(action,extra={}){
 stopPlayback();stopRecording(true);
 try{await command(action,extra);await refresh();}
 catch(error){notice(error.message,true);}
}
function renderTurns(){
 const revision=state.session_id+":"+state.revision+":"+state.turns.map(t=>t.delivery).join(",");
 if(displayedRevision===revision)return;
 displayedRevision=revision;
 const fragment=document.createDocumentFragment();
 for(const turn of state.turns){
  const box=document.createElement("div");box.className="turn "+turn.role;
  if(turn.deleted||!turn.context_valid)box.classList.add("invalid");
  const meta=document.createElement("small");meta.textContent=(turn.role==="user"?"用户":"伙伴")+" · "+(turn.body==="reachy"?"Reachy":"Go2")+" · "+turn.source+" · "+turn.delivery;
  const text=document.createElement("div");text.textContent=turn.deleted?"已删除":turn.text;
  box.append(meta,text);
  if(turn.role==="user"&&!turn.deleted){
   for(const [label,remove] of [["更正",false],["删除",true]]){
    const button=document.createElement("button");button.textContent=label;
    button.addEventListener("click",async()=>{
     let value=remove?null:window.prompt("更正这条输入，后续模型将使用新内容：",turn.text);
     if(!remove&&value===null)return;
     if(remove&&!window.confirm("删除这条输入，并使基于它的旧回复退出有效上下文？"))return;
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
 state=next;$("body").textContent=state.body_label;$("state").textContent=state.state==="speaking"&&!state.simulation?"机身播放中":labels[state.state]||state.state;
 $("session").textContent="场次 "+state.session_id.slice(0,10)+" · 记忆版本 "+state.revision;
 $("mode").textContent=state.mode==="model_auto"?"正常模式：千问识别 → 共享记忆 → DeepSeek → "+state.voice_profile.label:"当前为 WoZ 人工接管，模型不会自动生成回复";
 $("manual_area").hidden=state.mode!=="woz";
 $("voice").textContent="统一声线："+state.voice_profile.label;
 $("configured").textContent="DeepSeek："+(state.providers.deepseek_configured?"密钥已配置":"待配置")+"；千问："+(state.providers.qwen_configured?"密钥已配置":"待配置");
 if(!configurationLoaded){
  for(const name of ["deepseek_url","deepseek_model","qwen_url","qwen_model","tts_engine","qwen_tts_url","qwen_tts_model","qwen_tts_voice"])$(name).value=state.providers[name];
  configurationLoaded=true;
 }
 if(!devicesLoaded&&state.devices.reachy&&state.devices.go2){
  $("output_mode").value=state.output_mode;
  $("reachy_url").value=state.devices.reachy.config.url;
  $("reachy_audio_path").value=state.devices.reachy.config.audio_path||"usb";
  for(const name of ["network","ip","key_file"])$("go2_"+name).value=state.devices.go2.config[name]||"";
  devicesLoaded=true;
 }
 const connecting=Object.values(state.devices).some(device=>device.state==="connecting");
 for(const body of ["reachy","go2"]){
  const device=state.devices[body];if(!device)continue;
  const deviceLabels={disconnected:"未连接",connecting:"连接中，可点击停止取消",ready:"已连接，机身出声待现场确认",fault:"连接需要处理"};
  $(body+"_device").textContent=(deviceLabels[device.state]||device.state)+(device.error?"："+device.error:"");
  $("connect_"+body).disabled=connecting;
  for(const action of ["read_","set_"])$(action+body+"_volume").disabled=!device.connected;
  const volume=$(body+"_volume");
  if(device.volume!==null&&volume.dataset.actual!==String(device.volume)&&document.activeElement!==volume){volume.value=device.volume;volume.dataset.actual=String(device.volume);}
 }
 $("output_description").textContent=state.simulation?"电脑排练：共享记忆与在线模型是真实的，Reachy／Go2 为模拟身体，声音来自电脑。":"机器人机身：语音只发送给当前已连接的身体。接口确认和源端结束不等于已听到，请在播完后现场确认。";
 renderTurns();
 $("events").replaceChildren(...state.events.slice(-12).map(event=>{const row=document.createElement("div");row.textContent=event.utc.slice(11,19)+" "+event.event+" · "+(event.body||"无当前身体");return row;}));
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
 const payload={};for(const name of ["deepseek_url","deepseek_model","qwen_url","qwen_model","deepseek_key","qwen_key","tts_engine","qwen_tts_url","qwen_tts_model","qwen_tts_voice"])payload[name]=$(name).value;
 try{await api("settings",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});$("deepseek_key").value="";$("qwen_key").value="";notice("本机配置已保存。建立场次后可以开始对话。");await refresh();}
 catch(error){notice(error.message,true);}
});
$("new").addEventListener("click",()=>{if(state?.turns.length&&!confirm("新场次会清空当前对话记忆，继续？"))return;perform("new",{group:$("group").value});});
$("input").addEventListener("submit",async event=>{
 event.preventDefault();const text=$("text").value.trim();if(!text)return;
 stopPlayback();stopRecording(true);
 try{await command("input",{text});$("text").value="";notice("已写入共同记忆，正在处理。");await refresh();}
 catch(error){notice(error.message,true);}
});
for(const body of ["reachy","go2"])$(body).addEventListener("click",()=>perform("switch",{body,continue:state.mode==="model_auto"&&state.turns.some(t=>t.role==="user"&&!t.deleted)}));
for(const [id,action] of [["stop","stop"],["pause","pause"],["takeover","takeover"],["resume","resume"],["retry","reply"]])$(id).addEventListener("click",()=>perform(action));
$("manual").addEventListener("click",()=>perform("manual",{text:$("manual_text").value}));
$("play").addEventListener("click",playCurrent);
$("apply_output").addEventListener("click",()=>perform("output",{mode:$("output_mode").value}));
for(const body of ["reachy","go2"]){
 $("connect_"+body).addEventListener("click",()=>perform("connect",{body,settings:body==="reachy"?{url:$("reachy_url").value,audio_path:$("reachy_audio_path").value}:{network:$("go2_network").value,ip:$("go2_ip").value,key_file:$("go2_key_file").value}}));
 $("disconnect_"+body).addEventListener("click",()=>perform("disconnect",{body}));
 $("read_"+body+"_volume").addEventListener("click",()=>perform("volume",{body}));
 $("set_"+body+"_volume").addEventListener("click",()=>perform("volume",{body,level:Number($(body+"_volume").value)}));
}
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
  const capture=new WozRecording.Capture();capture.epoch=state.body_epoch;recorder=capture;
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
 fetch("/api/workshop/command",{method:"POST",keepalive:true,headers:{"X-WOZ-Token":token,"Content-Type":"application/json"},body:JSON.stringify({action:"stop"})}).catch(()=>{});
});
async function poll(){try{await refresh();}catch(error){notice(error.message,true);}setTimeout(poll,650);}
notice("先保存本机模型配置，再建立测试场次。默认使用电脑排练；连接设备后可显式选择机器人机身。");
poll();
