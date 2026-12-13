// Lokale Sprachaufnahmen, dezente Synthesizer-Begleitung und Untertitel.
import {execFileSync} from "node:child_process";
import {mkdirSync, writeFileSync} from "node:fs";
import assert from "node:assert/strict";
mkdirSync("build",{recursive:true});
mkdirSync("dist",{recursive:true});
import {duration,cues,at} from "./timeline.mjs";
const rate=48000;
const mix=new Float32Array(duration*rate);
const clock=t=>new Date(Math.round(t*1000)).toISOString().slice(11,23).replace(".",",");
function note(start,midi,length,gain,attack,decay) {
  const pitch=440*2**((midi-69)/12)*Math.PI*2;
  const offset=Math.round(rate*start);
  for(let i=0;i<length*rate && i+offset<mix.length;i++){
    const t=i/rate;
    const amplitude=gain*Math.min(1,t/attack,(length-t)/.18)*Math.exp(-t*decay);
    mix[offset+i]+=amplitude*(Math.sin(pitch*t)+.18*Math.sin(pitch*t*2.002));
  }
}
const subtitles=cues.map(({start,text},i)=>{
  const path="build/thorsten/"+i+".wav";
  const buffer=execFileSync("ffmpeg",["-v","error","-i",path,"-af","highpass=f=75,loudnorm=I=-18:TP=-2.5:LRA=9","-ar",String(rate),"-ac","1","-f","f32le","-"],{maxBuffer:3000000});
  const clip=new Float32Array(buffer.buffer,buffer.byteOffset,buffer.byteLength/4);
  const limit=cues[i+1]?.start??duration;
  const end=start+clip.length/rate;
  assert.ok(clip.length>rate && end<=limit,"Sprachclip "+i+" fehlt oder ist zu lang");
  let peak=0;
  for(const sample of clip) peak=Math.max(peak,Math.abs(sample));
  assert.ok(peak>.03,"Sprachclip "+i+" ist stumm");
  const offset=Math.round(start*rate);
  for(let n=0;n<clip.length;n++) mix[n+offset]+=clip[n]*Math.min(1,n/240,(clip.length-n)/300);
  return (i+1)+"\n"+clock(start)+" --> "+clock(Math.min(end+.19,limit-.08))+"\n"+text;
});
const sampleEnd=Math.floor(at("seconds")*rate);
execFileSync("ffmpeg",["-v","error","-y","-f","f32le","-ar",String(rate),"-ac","1","-i","-",
  "-c:a","aac","-b:a","160k","dist/Hoerprobe.m4a"],{input:Buffer.from(mix.buffer,0,sampleEnd*4)});
for(const start of [0,duration-4.1]){
  [45,52,59,61].forEach((m,j)=>note(start+.11*j,m,3.8,j===0?.025:.014,.36,.52));
}
for(let i=0;i<mix.length;i++) mix[i]*=Math.min(1,(mix.length-i)/rate/.72);
writeFileSync("dist/NATSForge.de.srt",subtitles.join("\n\n")+"\n");
execFileSync("ffmpeg",["-v","error","-y","-f","f32le","-ar",String(rate),"-ac","1","-i","-",
  "-af","loudnorm=I=-16:TP=-2:LRA=8","-ar",String(rate),"build/mix.wav"],{input:Buffer.from(mix.buffer)});
