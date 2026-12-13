import {spawn, execFile, execFileSync} from "node:child_process";
import {mkdirSync, writeFileSync} from "node:fs";
import {once} from "node:events";
import {frame} from "./scenes.mjs";
import {duration,at} from "./timeline.mjs";

mkdirSync("build",{recursive:true});
mkdirSync("dist",{recursive:true});
function raster(t) {
  return new Promise((resolve,reject)=>{
    const task = execFile("rsvg-convert", [], {encoding:"buffer",maxBuffer:10_000_000},
      (err,out)=>err ? reject(err) : resolve(out));
    task.stdin.end(frame(t));
  });
}
writeFileSync("dist/Titel.png",await raster(2.6));
if(process.argv.includes("--preview")) {
  const samples=["rule","actual","value","locked","failure","repair","gate","review","changes","apply","confirm"];
  const times=samples.map(k=>at(k)+({rule:3,gate:3.85,review:3.65}[k]??1.32));
  for (const [i,t] of [2.6,...times].entries())
    writeFileSync("build/scene-"+String(i).padStart(2,"0")+".png", await raster(t));
  execFileSync("ffmpeg", ["-v","error","-y","-pattern_type","glob","-i","build/scene-*.png",
    "-vf","scale=640:360,tile=3x4","-frames:v","1","-q:v","2","dist/Storyboard.jpg"]);
} else {
  const encoder=spawn("ffmpeg",["-v","error","-y","-f","image2pipe","-framerate","25","-c:v","png",
    "-i","pipe:0","-c:v","libx264","-preset","veryfast","-crf","16","-pix_fmt","yuv420p",
    "-vf","scale=out_color_matrix=bt709","-colorspace","bt709","-color_primaries","bt709",
    "-color_trc","bt709","build/bild.mp4"],{stdio:["pipe","inherit","inherit"]});
  const done=once(encoder,"close");
  const pending=[];
  for(let n=0;n<duration*25;n++){
    while(n+pending.length<duration*25 && pending.length<6) pending.push(raster((n+pending.length)/25));
    if(!encoder.stdin.write(await pending.shift())) await once(encoder.stdin,"drain");
    if(n%125===0) console.log(n/25,"s");
  }
  encoder.stdin.end();
  if((await done)[0]!==0) throw Error("FFmpeg konnte das Video nicht schreiben.");
}
