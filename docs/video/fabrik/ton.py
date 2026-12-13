"""Render the introduction with the same voice, model and settings as the case study."""
import json
import subprocess
import sys
import wave
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE.parent / "langfassung"))
import narrate as voice  # noqa: E402

WORK = BASE.parent / "build" / "fabrik"
WORK.mkdir(parents=True, exist_ok=True)
voice.WORK = WORK
STEM = BASE.parent / "dist" / "NATSForge-Softwarefabrik"
STEM.parent.mkdir(parents=True, exist_ok=True)
RATE = voice.RATE


def speak():
    model = voice.PiperVoice.load(voice.MODEL)
    cues, chapters = [], []
    gap = 0.8
    with wave.open(str(WORK / "mix.wav"), "wb") as target:
        target.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        for raw in (BASE / "sprecher.md").read_text().splitlines():
            if raw.startswith("# "):
                continue
            if raw.startswith("## "):
                chapters.append({"title": raw[3:], "first": len(cues)})
                gap = 1.15 if cues else 0.8
                continue
            if not raw:
                gap = max(gap, 0.8)
                continue
            pronunciation = raw
            for key, word in (("NATS JetStream", "Näts Dschett Striem"), ("Gate", "Gäit"),
                              ("Reviewers", "Riwjuers"), ("Reviewer", "Riwjuer"),
                              ("Builder", "Bilder"), ("Chat", "Tschätt"), ("Code", "Kohd"),
                              ("107", "hundertsieben"), ("Git ", "Gitt "), ("KI.", "K I.")):
                pronunciation = pronunciation.replace(key, word)
            i = len(cues)
            line = {"text": pronunciation}
            voice.synthesize(model, line, i)
            target.writeframes(bytes(2*round(gap*RATE)))
            start = round(target.tell()/RATE, 3)
            with wave.open(str(WORK / f"{i:03}.wav"), "rb") as source:
                target.writeframes(source.readframes(line["samples"]))
            end = round(target.tell()/RATE, 3)
            cut = round((start - min(gap*.6, .48))*25)
            if chapters[-1]["first"] == i:
                chapters[-1]["start"] = cut/25 if i else 0
            cues.append({"start": start, "end": end, "cut": cut if i else 0,
                         "text": raw, "chapter": len(chapters)-1})
            print(i, start, end, raw, flush=True)
            gap = .34
        frames = round((target.tell()/RATE+2)*25)
        target.writeframes(bytes(2*(frames*(RATE//25)-target.tell())))
    data = {"frames": frames, "chapters": chapters, "cues": cues}
    (WORK/"film.json").write_text(json.dumps(data, ensure_ascii=False, indent=2))
    entries = []
    for i, cue in enumerate(cues):
        timing = voice.timestamp(cue["start"])+" --> "+voice.timestamp(cue["end"])
        entries.append("\n".join([str(i+1), timing, *voice.subtitle_lines(cue["text"])]))
    STEM.with_suffix(".de.srt").write_text("\n\n".join(entries)+"\n")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(WORK/"mix.wav"),
                    "-af", "highpass=f=70,loudnorm=I=-16:TP=-2:LRA=8", "-ar", "48000",
                    "-c:a", "aac", "-b:a", "160k", str(WORK/"stimme.m4a")], check=True)


if __name__ == "__main__":
    speak()
