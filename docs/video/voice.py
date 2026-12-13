"""Render German narration with Piper and a dedicated German voice."""

import json
import wave
from pathlib import Path
from urllib.request import urlretrieve

from piper import PiperVoice, SynthesisConfig

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "build" / "thorsten"
MODEL = "de_DE-thorsten-high.onnx"
URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main/de/de_DE/thorsten/high/"


def main():
    OUT.mkdir(exist_ok=True, parents=True)
    for name in (MODEL, MODEL + ".json", "MODEL_CARD"):
        path = OUT / name
        if not path.exists():
            temp = path.with_suffix(".part")
            urlretrieve(URL + name, temp)
            temp.replace(path)
    voice = PiperVoice.load(OUT / MODEL)
    cues = json.loads((ROOT / "sprecher.json").read_text())
    for i, (scene, subtitle, _, *spoken) in enumerate(cues):
        text = spoken[0] if spoken else subtitle.replace("\n", " ")
        config = SynthesisConfig(length_scale=1.02, noise_scale=0.63, noise_w_scale=0.74)
        path = OUT / f"{i}.wav"
        with wave.open(str(path), "wb") as target:
            voice.synthesize_wav(text, target, syn_config=config)
        with wave.open(str(path), "rb") as audio:
            seconds = audio.getnframes() / audio.getframerate()
        if not 1 < seconds < 12:
            raise ValueError(f"Check clip {i}, length {seconds}")
        print(scene, f"{seconds:.2f}", subtitle.replace("\n", " "))


if __name__ == "__main__":
    main()
