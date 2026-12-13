import {execFileSync} from "node:child_process";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";

const probe = path => JSON.parse(execFileSync("ffprobe", [
  "-v", "error", "-show_streams", "-show_format", "-of", "json", path
]));
import {duration,cues} from "./timeline.mjs";
const subs = readFileSync("dist/NATSForge.de.srt", "utf8").trim().split("\n\n");
assert.equal(subs.length, cues.length);
const seconds = s => s.replace(",", ".").split(":").reduce((n, v) => n * 60 + Number(v), 0);
subs.forEach((s, i) => {
  const [id, timing, ...lines] = s.split("\n");
  const [start, end] = timing.split(" --> ").map(seconds);
  assert.equal(Number(id), i + 1);
  assert.equal(lines.join("\n"), cues[i].text);
  assert.equal(start, cues[i].start);
  assert.ok(end > start && end <= (cues[i+1]?.start ?? duration));
});
const path = "dist/NATSForge.mp4";
const {streams, format} = probe(path);
assert.equal(Number(format.duration), duration);
assert.deepEqual(streams.map(s => s.codec_name), ["h264", "aac", "mov_text"]);
assert.deepEqual([streams[0].width, streams[0].height, Number(streams[0].nb_frames)], [1920,1080,duration*25]);
assert.equal(streams[0].pix_fmt, "yuv420p");
for (const s of streams.slice(1)) assert.equal(s.tags.language, "deu");
execFileSync("ffmpeg", ["-xerror", "-v", "error", "-i", path, "-f", "null", "-"]);
const embedded = execFileSync("ffmpeg", ["-v","error","-i",path,"-map","0:s:0","-f","srt","-"], {encoding:"utf8"});
assert.equal(embedded.replaceAll("\r","").trim(), subs.join("\n\n"));
console.log("OK ·",duration,"s · Full HD · AAC · deutsche Untertitel");
