"use strict";
class WozPcm extends AudioWorkletProcessor {
 constructor(){
  super();this.finished=false;this.count=0;
  this.port.onmessage=event=>{
   if(event.data.type==="finish"){
    this.finished=true;this.port.postMessage({type:"finished"});
   }
  };
 }
 process(inputs){
  const channel=inputs[0]?.[0];
  if(!this.finished&&channel&&this.count<sampleRate*30){
   const copy=channel.slice(0,Math.min(channel.length,sampleRate*30-this.count));
   this.count+=copy.length;this.port.postMessage({type:"pcm",samples:copy},[copy.buffer]);
  }
  return true;
 }
}
registerProcessor("woz-pcm",WozPcm);
