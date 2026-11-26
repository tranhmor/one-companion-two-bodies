"use strict";
// Capture PCM directly so each submission is a complete WAV, independent of
// browser-specific WebM/Opus container finalization.
(() => {
 function wav(chunks, sampleRate) {
  const count=chunks.reduce((n,chunk)=>n+chunk.length,0);
  if(!Number.isFinite(sampleRate)||sampleRate<8000||sampleRate>192000)throw new Error("录音采样率无效");
  if(count<sampleRate*0.5)throw new Error("录音太短，请说完一句话后再结束录音");
  if(count>sampleRate*30.1)throw new Error("每次录音最多30秒");
  const samples=new Float32Array(count);let offset=0;
  for(const chunk of chunks){samples.set(chunk,offset);offset+=chunk.length;}
  const length=Math.min(16000*30,Math.floor(count*16000/sampleRate));
  const buffer=new ArrayBuffer(44+length*2),view=new DataView(buffer);
  const text=(at,value)=>{for(let i=0;i<value.length;i++)view.setUint8(at+i,value.charCodeAt(i));};
  text(0,"RIFF");view.setUint32(4,36+length*2,true);text(8,"WAVE");text(12,"fmt ");
  view.setUint32(16,16,true);view.setUint16(20,1,true);view.setUint16(22,1,true);
  view.setUint32(24,16000,true);view.setUint32(28,32000,true);view.setUint16(32,2,true);view.setUint16(34,16,true);
  text(36,"data");view.setUint32(40,length*2,true);
  for(let i=0;i<length;i++){
   // Average the source interval when downsampling; do not alias a lone sample.
   const from=i*sampleRate/16000,to=Math.min(count,(i+1)*sampleRate/16000);
   let sum=0,weight=0;
   for(let j=Math.floor(from);j<Math.ceil(to);j++){
    const width=Math.min(to,j+1)-Math.max(from,j);
    sum+=(Number.isFinite(samples[j])?samples[j]:0)*width;weight+=width;
   }
   const value=Math.max(-1,Math.min(1,sum/weight));
   view.setInt16(44+i*2,value<0?value*32768:value*32767,true);
  }
  return new Blob([buffer],{type:"audio/wav"});
 }

 class Capture {
  constructor(environment=globalThis){
   this.env=environment;this.state="new";this.chunks=[];this.samples=0;
   this.discard=false;this.context=null;this.stream=null;this.node=null;this.timer=null;
   this.done=null;this.finish=null;this.fail=null;
  }
  async start(device=""){
   if(this.state!=="new")throw new Error("录音已结束，请重新开始");
   this.state="starting";
   try{
    this.stream=await this.env.navigator.mediaDevices.getUserMedia({audio:{
     ...(device?{deviceId:{exact:device}}:{}),channelCount:1,echoCancellation:true,noiseSuppression:true}});
    if(this.discard){await this.release();return false;}
    this.context=new this.env.AudioContext({sampleRate:16000});
    if(!this.context.audioWorklet)throw new Error("当前浏览器不支持录音，请使用新版 Edge 或 Chrome");
    await this.context.audioWorklet.addModule("/static/recording-worklet.js");
    if(this.discard){await this.release();return false;}
    this.node=new this.env.AudioWorkletNode(this.context,"woz-pcm",{channelCount:1,channelCountMode:"explicit"});
    this.source=this.context.createMediaStreamSource(this.stream);
    this.silence=this.context.createGain();this.silence.gain.value=0;
    this.done=new Promise((resolve,reject)=>{this.finish=resolve;this.fail=reject;});
    this.node.port.onmessage=event=>{
     if(event.data.type==="pcm"){
      this.samples+=event.data.samples.length;
      if(this.samples<=this.context.sampleRate*30.1)this.chunks.push(event.data.samples);
     }else if(event.data.type==="finished")this.finish();
    };
    this.source.connect(this.node);this.node.connect(this.silence);this.silence.connect(this.context.destination);
    await this.context.resume();
    if(this.discard){await this.stop(true);return false;}
    if(this.context.state!=="running")throw new Error("浏览器尚未允许收音，请重新点击开始录音");
    this.state="recording";return true;
   }catch(error){await this.release();throw error;}
  }
  async stop(discard=false){
   this.discard ||= discard;
   if(this.stopping)return this.stopping;
   if(this.state==="new"||this.state==="starting"&&!this.node){this.discard=true;return null;}
   if(this.state==="ended")return null;
   this.state="finishing";
   this.stopping=(async()=>{
    try{
     this.timer=setTimeout(()=>this.fail(new Error("录音收尾超时，请重试")),2000);
     this.node.port.postMessage({type:"finish"});
     await this.done; // Final PCM message arrives before the finish acknowledgement.
     if(this.discard)return null;
     return wav(this.chunks,this.context.sampleRate);
    }finally{clearTimeout(this.timer);await this.release();}
   })();
   return this.stopping;
  }
  async release(){
   this.state="ended";
   for(const item of [this.source,this.node,this.silence])if(item)item.disconnect();
   if(this.stream)this.stream.getTracks().forEach(track=>track.stop());
   if(this.context&&this.context.state!=="closed")await this.context.close();
   this.chunks=[];
  }
 }
 globalThis.WozRecording={wav,Capture};
})();
