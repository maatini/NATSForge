import {readFileSync} from "node:fs";
import {execFileSync} from "node:child_process";
import assert from "node:assert/strict";
const plan=JSON.parse(readFileSync("../build/langfassung/timing.json"));
const file="../dist/NATSForge-Langfassung";
const secs=Number(execFileSync("ffprobe",["-v","error","-show_entries","format=duration","-of","csv=p=0",file+".m4a"]));
assert.ok(secs>=360 && secs<=480 && Math.abs(plan.duration-secs)<.1);
const cues=readFileSync(file+".de.srt","utf8").trim().split("\n\n");
let last=0;
assert.equal(plan.chapters.length,9);
assert.equal(plan.chapters.flatMap(c=>c.shots).length,36);
let n=0;
for (const chapter of plan.chapters) {
  assert.equal(chapter.shots.length,4);
  for (const shot of chapter.shots) {
    assert.ok(shot.action && shot.label && shot.lines.length);
    for(const line of shot.lines){
      assert.ok(line.start>=last && line.end>line.start && line.end<=secs);
      assert.ok(cues[n].replaceAll("\n"," ").endsWith(line.text));
      assert.ok(cues[n].split("\n").length<=4);
      assert.ok(line.text.length<=90, line.text);
      last=line.end;
      n++;
    }
  }
}
assert.equal(n,cues.length);
execFileSync("ffmpeg",["-v","error","-xerror","-i",file+".m4a","-f","null","-"]);
console.log(n,"Sprechabschnitte,",secs,"Sekunden, 36 Einstellungen.");
