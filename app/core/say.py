"""Monday's natural voice on this PC (docs/adr/0032): Kokoro-82M through ONNX Runtime, in the voice environment, on its pipes. Nothing leaves the
laptop, and a sentence comes back faster than it plays, so a long answer is said a sentence at a time and a new request drops what is left.

Words become phonemes with the espeak-ng that ships inside Piper (the wheel already on this PC), and phonemes become sound with Kokoro's model
(E:\\monday\\voice\\kokoro: kokoro-v1.0.fp16.onnx, voices-v1.0.bin, config.json: its token table). Kokoro's voices are Apache-2.0.

    in:  {"id", "text", "voice", "speed"} one JSON line each
    out: {"type": "ready", "load_s", "voices": […]} · {"id", "wav": base64 of a 24 kHz mono 16-bit WAV, "ms", "seconds"} · {"id", "error": why}

    python -m core.say                         the engine (Core starts it: core/speech.py Natural)
    python -m core.say --say "words" out.wav   one sentence to a file
    python -m core.say --check                 what needs no model (the same without the voice environment)
"""
import base64
import io
import json
import os
import re
import sys
import time
import wave
from pathlib import Path

from . import PLACE
from .audio import leave, step_back

DIR = Path(os.environ.get("MONDAY_KOKORO_DIR") or os.path.join(PLACE, "voice", "kokoro"))
MODEL, VOICES, VOCAB = "kokoro-v1.0.fp16.onnx", "voices-v1.0.bin", "config.json"
RATE = 24000
THREADS = 8                 # ONNX Runtime's CPU threads: measured here, a 2.4 s sentence in 1.0 s with 8, 1.6 s with 4, 2.3 s with 2 (ADR-0032)
MAX_TOKENS = 510            # the model's own limit per call
VOICE = "af_heart"          # the voice unless the owner picked another (Kokoro's best-graded American English one)
HINDI_VOICE = "hf_alpha"    # text in Devanagari is said in Kokoro's Hindi voice, whatever the English one is
LANGS = {"a": "en-us", "b": "en", "h": "hi", "e": "es", "f": "fr-fr", "i": "it", "p": "pt-br"}  # a voice's first letter -> espeak's language
FADE_S = 0.004              # no click at either end
TAIL_S = 0.06               # silence kept after a sentence: pieces join with a breath, not a gap


def spoken_lang(text, voice):
    """-> (espeak's language, the voice): Devanagari is Hindi; else the voice's own language."""
    if re.search(r"[\u0900-\u097F]", text or ""):
        return "hi", HINDI_VOICE
    v = voice or VOICE
    return LANGS.get(v[:1], "en-us"), v


def wav_bytes(pcm16, rate=RATE):
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm16)
    return b.getvalue()


class Kokoro:
    def __init__(self, folder=DIR, threads=THREADS):
        import numpy as np
        import onnxruntime as ort
        from piper import espeakbridge
        from piper.phonemize_espeak import ESPEAK_DATA_DIR
        self.np, self.bridge = np, espeakbridge
        espeakbridge.initialize(str(ESPEAK_DATA_DIR))
        o = ort.SessionOptions()
        o.intra_op_num_threads, o.inter_op_num_threads = threads, 1
        self.sess = ort.InferenceSession(str(Path(folder) / MODEL), sess_options=o, providers=["CPUExecutionProvider"])
        self.voices = dict(np.load(Path(folder) / VOICES))
        self.vocab = json.loads((Path(folder) / VOCAB).read_text(encoding="utf-8"))["vocab"]

    def phonemes(self, text, lang):
        self.bridge.set_voice(lang)
        out = ""
        for ph, term, _end in self.bridge.get_phonemes(text):
            out += re.sub(r"\([^)]+\)", "", ph) + term + " "
        return "".join(c for c in " ".join(out.split()) if c in self.vocab)

    def say(self, text, voice=None, speed=1.0):
        """Words -> mono float32 at RATE; a text too long for one call is said in pieces joined at its spaces."""
        np = self.np
        lang, voice = spoken_lang(text, voice)
        if voice not in self.voices:
            voice = VOICE
        ph = self.phonemes(text, lang)
        if not ph:
            raise ValueError("nothing to say")
        pieces, rest = [], ph
        while len(rest) > MAX_TOKENS:
            cut = rest.rfind(" ", 0, MAX_TOKENS)
            cut = cut if cut > 0 else MAX_TOKENS
            pieces.append(rest[:cut])
            rest = rest[cut:].strip()
        pieces.append(rest)
        out = []
        for p in pieces:
            tok = [self.vocab[c] for c in p]
            style = self.voices[voice][len(tok)]
            a = self.sess.run(None, {"tokens": [[0, *tok, 0]], "style": style, "speed": np.array([float(speed)], np.float32)})[0]
            out.append(np.asarray(a, np.float32).reshape(-1))
        return np.concatenate(out)

    def pcm(self, x):
        """The model's float samples -> 16-bit PCM, trimmed, faded and at a steady level (every sentence alike)."""
        np = self.np
        e = np.abs(x)
        on = np.nonzero(e > 0.004)[0]
        if len(on):
            x = x[max(0, on[0] - int(0.01 * RATE)):min(len(x), on[-1] + int(TAIL_S * RATE))]
        k = len(x) // 512
        if k >= 3:
            fr = np.sqrt(np.mean(x[:k * 512].reshape(k, 512) ** 2, axis=1))
            rms = float(np.sqrt(np.mean(np.sort(fr)[-max(k // 2, 2):] ** 2)))
            peak = float(np.abs(x).max()) or 1.0
            x = x * min(0.16 / max(rms, 1e-4), 0.89 / peak)  # about -16 dBFS of speech, its peaks under -1 dB
        n = min(int(FADE_S * RATE), len(x) // 2)
        if n:
            ramp = np.linspace(0.0, 1.0, n, dtype=np.float32)
            x[:n] *= ramp
            x[-n:] *= ramp[::-1]
        return (np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes()


def serve():
    out, sys.stdout = sys.stdout, sys.stderr  # (stdout carries only the protocol)

    def tell(**ev):
        out.write(json.dumps(ev) + "\n")
        out.flush()
    t = time.monotonic()
    try:
        k = Kokoro()
        k.pcm(k.say("Ready.", VOICE))  # (its first sentence is its slowest: spent here, not on the owner)
    except Exception as e:
        tell(type="error", message=f"The voice didn't load: {str(e)[:240]}")
        return 1
    step_back()
    tell(type="ready", load_s=round(time.monotonic() - t, 2), voices=sorted(k.voices))
    for line in sys.stdin:
        try:
            c = json.loads(line)
        except ValueError:
            continue
        if c.get("op") == "quit":
            break
        t = time.monotonic()
        try:
            pcm = k.pcm(k.say(str(c.get("text") or ""), c.get("voice"), float(c.get("speed") or 1.0)))
            tell(id=c.get("id"), wav=base64.b64encode(wav_bytes(pcm)).decode(), ms=round((time.monotonic() - t) * 1000), seconds=round(len(pcm) / 2 / RATE, 2))
        except Exception as e:
            tell(id=c.get("id"), error=str(e)[:240])
    leave()  # (from in here, nothing given back first: freeing the voice took over 25 s on a full PC, 2026-12-26)


if __name__ == "__main__":
    if "--check" in sys.argv:
        assert spoken_lang("Hello", None) == ("en-us", VOICE) and spoken_lang("Hello", "bf_emma") == ("en", "bf_emma")
        assert spoken_lang("नमस्ते दोस्त", "af_heart") == ("hi", HINDI_VOICE), "Devanagari is said in the Hindi voice"
        assert wav_bytes(b"\0\0" * 240)[:4] == b"RIFF"
        print("say self-check: OK")
    elif "--say" in sys.argv:
        i = sys.argv.index("--say")
        k = Kokoro()
        t = time.monotonic()
        pcm = k.pcm(k.say(sys.argv[i + 1], sys.argv[i + 3] if len(sys.argv) > i + 3 else None))
        print(round(time.monotonic() - t, 2), "s for", round(len(pcm) / 2 / RATE, 2), "s of speech")
        Path(sys.argv[i + 2]).write_bytes(wav_bytes(pcm))
    else:
        leave(serve())  # (as core.hear: Windows takes the memory back faster than Python does)
