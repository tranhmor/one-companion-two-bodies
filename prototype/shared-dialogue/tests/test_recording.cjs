"use strict";
const assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
require(path.resolve(__dirname,"../static/recording.js"));
const {wav,Capture}=globalThis.WozRecording;
async function main(){
 const buffer=await wav([new Float32Array(48000).fill(0.5)],48000).arrayBuffer();
 const view=new DataView(buffer);
 assert.equal(Buffer.from(buffer).subarray(0,4).toString(),"RIFF");
 assert.equal(view.getUint32(24,true),16000);assert.equal(view.getUint16(22,true),1);
 assert.equal(view.getUint32(40,true),32000);assert.equal(view.getInt16(44,true),16383);
 assert.throws(()=>wav([new Float32Array(100)],16000),/太短/);
 assert.throws(()=>wav([new Float32Array(16000*31)],16000),/30秒/);
 const fixture=process.argv[2];if(fixture)fs.writeFileSync(fixture,Buffer.from(buffer));
 let stopped=0,closed=0,sendFinish;
 const stream={getTracks:()=>[{stop:()=>{stopped++;}}]};
 class Context{
  constructor(){this.sampleRate=16000;this.state="running";this.destination={};this.audioWorklet={addModule:async()=>{}};}
  createMediaStreamSource(){return{connect(){},disconnect(){}};}
  createGain(){return{gain:{},connect(){},disconnect(){}};}
  async resume(){}async close(){closed++;this.state="closed";}
 }
 class Node{
  constructor(){this.port={postMessage:()=>{sendFinish=()=>{
   this.port.onmessage({data:{type:"pcm",samples:new Float32Array(16000)}});
   this.port.onmessage({data:{type:"finished"}});
  };}};}
  connect(){}disconnect(){}
 }
 const env={navigator:{mediaDevices:{getUserMedia:async()=>stream}},AudioContext:Context,AudioWorkletNode:Node};
 const first=new Capture(env);assert.equal(await first.start(),true);
 const result=first.stop();assert.equal(stopped,0,"mic released before final samples");
 sendFinish();assert.equal((await result).size,32044);assert.equal(stopped,1);assert.equal(closed,1);
 const cancelled=new Capture(env);await cancelled.start();
 const pending=cancelled.stop();const discard=cancelled.stop(true);sendFinish();
 assert.equal(await pending,null,"late cancellation must discard pending recording");await discard;
 let permission;
 const waiting=new Capture({...env,navigator:{mediaDevices:{getUserMedia:()=>new Promise(resolve=>permission=resolve)}}});
 const opening=waiting.start();await waiting.stop(true);permission(stream);
 assert.equal(await opening,false,"cancel during permission must not start a recorder");
 assert.equal(waiting.state,"ended");
 console.log("5 recording checks passed: WAV conversion, limits, flush barrier, late cancellation, pending permission cancellation");
}
main().catch(error=>{console.error(error);process.exitCode=1;});
