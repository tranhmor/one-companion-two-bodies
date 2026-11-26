"""Isolated persistent inference worker. Parent can terminate synthesis on stop."""
import json
from pathlib import Path
import sys
import wave


def main():
    sys.path.insert(0, sys.argv[2])
    import numpy as np
    import sherpa_onnx
    folder = Path(sys.argv[1])
    config = sherpa_onnx.OfflineTtsConfig(
        model=sherpa_onnx.OfflineTtsModelConfig(
            kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(
                model=str(folder / "model.int8.onnx"), voices=str(folder / "voices.bin"),
                tokens=str(folder / "tokens.txt"), data_dir=str(folder / "espeak-ng-data"),
                dict_dir=str(folder / "dict"),
                lexicon=",".join(str(folder / name) for name in ("lexicon-us-en.txt", "lexicon-zh.txt"))),
            num_threads=2, provider="cpu"),
        rule_fsts=",".join(str(folder / name) for name in ("phone-zh.fst", "date-zh.fst", "number-zh.fst")),
        max_num_sentences=1)
    if not config.validate():
        raise ValueError("Invalid local model configuration")
    tts = sherpa_onnx.OfflineTts(config)
    for line in sys.stdin.buffer:
        try:
            payload = json.loads(line.decode("utf-8"))
            audio = tts.generate(payload["text"], sid=payload["sid"], speed=payload["speed"])
            pcm = (np.clip(np.asarray(audio.samples), -1, 1) * 32767).astype("<i2").tobytes()
            if not pcm:
                raise ValueError("Empty synthesized audio")
            with wave.open(payload["path"], "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(audio.sample_rate)
                out.writeframes(pcm)
            result = {"ok": True, "samples": len(pcm) // 2, "sample_rate": audio.sample_rate}
        except Exception as exc:
            result = {"ok": False, "error_type": type(exc).__name__}
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
