import {readFileSync} from "node:fs";
import {execFileSync} from "node:child_process";

const script=JSON.parse(readFileSync("sprecher.json"));
const gaps=script.map(cue=>cue[2]);
const lengths=script.map((_,i)=>Number(execFileSync("ffprobe",[
  "-v","error","-show_entries","format=duration","-of","csv=p=0","build/thorsten/"+i+".wav"
])));
const minimum=.44+lengths.reduce((sum,d,i)=>sum+d+gaps[i],0);
export const duration=Math.max(60,Math.ceil(minimum));
const extra=(duration-minimum)/script.length;
let cursor=.44;
export const cues=script.map(([role,text],i)=>{
  const start=Number(cursor.toFixed(3));
  const end=start+lengths[i];
  cursor=end+gaps[i]+extra;
  return {role,text,start,end};
});
export const at=role=>cues.find(c=>c.role===role).start-.23;
