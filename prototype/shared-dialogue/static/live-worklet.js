"use strict";
// Continuous microphone capture for realtime calls: 20 ms PCM16 frames at the context rate (16 kHz).
class LivePcm extends AudioWorkletProcessor {
 constructor(){super();this.size=Math.round(sampleRate/50);this.buf=new Int16Array(this.size);this.n=0;}
 process(inputs){
  const channel=inputs[0]?.[0];
  if(channel){
   for(let i=0;i<channel.length;i++){
    const v=Math.max(-1,Math.min(1,channel[i]));
    this.buf[this.n++]=v<0?v*32768:v*32767;
    if(this.n===this.size){this.port.postMessage(this.buf.buffer,[this.buf.buffer]);this.buf=new Int16Array(this.size);this.n=0;}
   }
  }
  return true;
 }
}
registerProcessor("live-pcm",LivePcm);
