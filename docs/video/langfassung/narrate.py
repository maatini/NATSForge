"""Produce a local narration, cue sheet and subtitle track for the long cut."""

import json
import subprocess
import wave
from pathlib import Path

from piper import PiperVoice, SynthesisConfig

BASE = Path(__file__).resolve().parent
WORK = BASE.parent / "build" / "langfassung"
OUTPUT = BASE.parent / "dist" / "NATSForge-Langfassung"
MODEL = BASE.parent / "build" / "thorsten" / "de_DE-thorsten-high.onnx"
RATE = 22050


def script():
    chapters = []
    for line in (BASE / "regie.md").read_text().splitlines():
        if line.startswith("## "):
            chapters.append({"title": line[3:], "shots": []})
        elif line.startswith("### "):
            chapters[-1]["shots"].append({"label": line[4:], "lines": []})
        elif line.startswith("Bild | "):
            chapters[-1]["shots"][-1]["action"] = line[7:]
        elif line.startswith("S | "):
            chapters[-1]["shots"][-1]["lines"].append({"text": line[4:]})
        elif line and not line.startswith("# "):
            raise ValueError(line)
    return chapters


def timestamp(seconds):
    m, rest = divmod(round(seconds * 1000), 60000)
    return f"00:{m:02}:{rest // 1000:02},{rest % 1000:03}"


def synthesize(model, line, index):
    text = line["text"]
    for word, pronunciation in [("NATSForge", "Näts Fordsch"), ("Codes", "Kodes"),
                                ("pytest", "Pai Test"), ("Python", "Paiton")]:
        text = text.replace(word, pronunciation)
    path = WORK / f"{index:03}.wav"
    config = SynthesisConfig(length_scale=1.02, noise_scale=0.63, noise_w_scale=0.74)
    with wave.open(str(path), "wb") as target:
        model.synthesize_wav(text, target, syn_config=config)
    with wave.open(str(path), "rb") as audio:
        assert (audio.getframerate(), audio.getsampwidth(), audio.getnchannels()) == (RATE, 2, 1)
        assert 0.6 < audio.getnframes() / RATE < 14, text
        line["samples"] = audio.getnframes()


def subtitle_lines(text):
    if len(text) <= 46:
        return [text]
    cuts = [i for i, c in enumerate(text) if c == " "]
    split = min(cuts, key=lambda i: abs(2*i - len(text)))
    return [text[:split], text[split+1:]]


def assemble(chapters):
    shots = [s for c in chapters for s in c["shots"]]
    speech = sum(line["samples"] for s in shots for line in s["lines"]) / RATE
    # Leave room to read the screen after each shot, without speeding up the voice.
    intra = 0.32
    between = max(0.65, min(2.6, (420-speech-3-intra*sum(len(s["lines"])-1 for s in shots))/len(shots)))
    entries = []
    with wave.open(str(WORK / "master.wav"), "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        for shot in shots:
            shot["start"] = round(out.tell()/RATE, 3)
            out.writeframes(bytes(2*round(RATE*(0.8 if not entries else .24))))
            for i, line in enumerate(shot["lines"]):
                if i:
                    out.writeframes(bytes(2*round(RATE*intra)))
                line["start"] = round(out.tell()/RATE, 3)
                with wave.open(str(WORK / f"{len(entries):03}.wav"), "rb") as src:
                    out.writeframes(src.readframes(line["samples"]))
                line["end"] = round(out.tell()/RATE, 3)
                timing = timestamp(line["start"])+" --> "+timestamp(line["end"])
                lines = subtitle_lines(line["text"])
                entries.append("\n".join([str(len(entries)+1), timing, *lines]))
            out.writeframes(bytes(2*round(RATE*(between-.24))))
            shot["end"] = round(out.tell()/RATE, 3)
        out.writeframes(bytes(2*round(RATE*2.44)))
        duration = shots[-1]["end"] = round(out.tell()/RATE, 3)
    print("Sprechzeit", speech, "Gesamtlänge", duration, flush=True)
    (WORK / "timing.json").write_text(json.dumps({"duration":duration,"chapters":chapters}, ensure_ascii=False))
    OUTPUT.with_suffix(".de.srt").write_text("\n\n".join(entries)+"\n")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(WORK/"master.wav"),
                    "-af", "highpass=f=70,loudnorm=I=-16:TP=-2:LRA=8", "-ar", "48000",
                    "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
                    str(OUTPUT.with_suffix(".m4a"))], check=True)


def main():
    WORK.mkdir(exist_ok=True, parents=True)
    OUTPUT.parent.mkdir(exist_ok=True)
    voice = PiperVoice.load(MODEL)
    chapters = script()
    i = 0
    for chapter in chapters:
        print(chapter["title"], flush=True)
        for shot in chapter["shots"]:
            for line in shot["lines"]:
                synthesize(voice, line, i)
                i += 1
    assemble(chapters)


if __name__ == "__main__":
    main()
