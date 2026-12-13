import {execFile,execFileSync as run,spawn} from "node:child_process";
import {writeFileSync as write,mkdirSync} from "node:fs";
import {once} from "node:events";
process.chdir(import.meta.dirname);
const {frame,frames,cues,chapters}=await import("./bild.mjs");
const out="../build/fabrik/",dist="../dist/NATSForge-Softwarefabrik";
const raster=html=>new Promise((resolve,reject)=>{
 const p=execFile("rsvg-convert",[],{encoding:"buffer",maxBuffer:10_000_000},(err,data)=>err?reject(err):resolve(data));
 p.stdin.end(html);
});
const end=i=>cues[i+1]?.cut??frames;
async function preview(){
 mkdirSync(out+"muster",{recursive:true});
 for(const [i,c] of cues.entries()){
  const img=await raster(frame(i,(end(i)-c.cut)/25-.08));
  write(out+"muster/"+String(i).padStart(2,"0")+".png",img);
  if(i===0)write(dist+".png",img);
 }
 for(let i=0;i<3;i++)run("ffmpeg",["-y","-v","error","-start_number",String(i*16),"-i",out+"muster/%02d.png","-vf","scale=480:270,tile=4x4","-frames:v","1","-q:v","2",out+"bogen"+i+".jpg"]);
}
async function render(){
 const meta=chapters.map(({title,start},j)=>"[CHAPTER]\nTIMEBASE=1/1000\nSTART="+Math.round(start*1000)+"\nEND="+Math.round((chapters[j+1]?.start??frames/25)*1000)+"\ntitle="+title+"\n").join("");
 write(out+"kapitel.txt",";FFMETADATA1\ntitle=NATSForge – Die Software-Fabrik\n"+meta);
 const encoder=spawn("ffmpeg",["-v","error","-y","-f","image2pipe","-framerate","25","-c:v","png","-i","pipe:0","-i",out+"stimme.m4a","-i",dist+".de.srt","-f","ffmetadata","-i",out+"kapitel.txt","-map","0:v","-map","1:a","-map","2:s","-map_metadata","3","-map_chapters","3","-metadata:s:a:0","language=deu","-metadata:s:s:0","language=deu","-disposition:s:0","0","-c:v","libx264","-preset","veryfast","-crf","16","-vf","scale=out_color_matrix=bt709,format=yuv420p,fade=in:d=0.28,fade=out:st="+(frames/25-.72)+":d=0.72","-colorspace","bt709","-color_primaries","bt709","-color_trc","bt709","-c:s","mov_text","-c:a","copy","-movflags","+faststart",dist+".mp4"],{stdio:["pipe","inherit","inherit"]});
 const done=once(encoder,"close");
 const queue=[];
 async function flush(){
  const {png,n}=queue.shift(),buf=await png;
  for(let j=0;j<n;j++)if(!encoder.stdin.write(buf))await once(encoder.stdin,"drain");
 }
 for(const [i,c] of cues.entries()){
  console.log("Szene",i,c.cut/25);
  let prev=null;
  for(let f=c.cut;f<end(i);f++){
   const html=frame(i,(f-c.cut)/25);
   if(html===prev){queue.at(-1).n++; continue}
   if(queue.length>=5)await flush();
   queue.push({png:raster(html),n:1});
   prev=html;
  }
 }
 while(queue.length)await flush();
 encoder.stdin.end();
 if((await done)[0]!==0)throw Error("Videoexport fehlgeschlagen");
 run(process.execPath,["check.mjs"],{stdio:"inherit"});
}
if(process.argv.includes("--preview"))await preview();
else await render();
