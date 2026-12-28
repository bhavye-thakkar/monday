"""Monday's 28 sounds, made here from numbers: no audio file, no one else's sound (the owner, 2026-12-23: sounds for everything, and a place to try
them: General's card "Sounds"). Three groups: what tells you something (with Sound), your own presses ("Sounds when I press") and the pet's own
("The pet's own sounds"); core/qtnotch.py plays them (play_tone).

A voice is (starts at ms, from Hz, to Hz, ms, gain, wave, decay): waves sine, tri, bell (three partials), noise, wob (a siren between its two Hz);
"pluck" dies away, "hold" stays. Up and down in a few ms, so none begins or ends with a click.

    python -m core.chimes --check     self-check: silent; the 28 as numbers (length, loudness, no click at the ends, all different)
"""
import functools
import io
import math
import random
import wave
from array import array

RATE, PEAK, LONGEST_MS, PRESS_MS = 22050, 0.5, 900, 160   # samples a second; the loudest at volume 1 (of full scale); how long one may be, and a press
ATTACK_MS, FADE_MS = 4, 12
GROUPS = (("tells", "Tells you something"), ("press", "When you press"), ("pet", "The pet itself"))
SOUNDS = {  # key -> (name, group, when it plays, voices)
    "needs": ("Two knocks", "tells", "When something needs your OK", ((0, 587, 587, 90, 1, "tri", "pluck"), (160, 880, 880, 160, 1, "bell", "pluck"))),
    "question": ("Raised eyebrow", "tells", "When an agent asks you a question", ((0, 523, 523, 70, .8, "tri", "pluck"), (80, 659, 784, 170, .8, "tri", "hold"))),
    "done": ("Little bow", "tells", "When a task is done", ((0, 523, 523, 80, .8, "bell", "pluck"), (75, 659, 659, 80, .8, "bell", "pluck"),
                                                           (150, 784, 784, 220, .9, "bell", "pluck"))),
    "verified": ("Green light", "tells", "When code is done and its tests passed", ((0, 523, 523, 70, .7, "sine", "pluck"), (70, 784, 784, 70, .7, "sine", "pluck"),
                                                                                (140, 1047, 1047, 70, .7, "sine", "pluck"), (210, 1319, 1319, 240, .8, "bell", "pluck"))),
    "error": ("Dropped spoon", "tells", "When something failed", ((0, 330, 262, 120, 1, "tri", "pluck"), (130, 262, 196, 200, 1, "tri", "pluck"))),
    "stopped": ("Soft brake", "tells", "When a task is stopped", ((0, 440, 294, 180, .8, "tri", "hold"),)),
    "prompt": ("Off we go", "tells", "When one of your agents starts on a prompt", ((0, 587, 587, 50, .7, "sine", "pluck"), (55, 698, 698, 70, .7, "sine", "pluck"))),
    "remind": ("Brass bell", "tells", "When a reminder, a timer or an alarm rings", ((0, 880, 880, 380, 1, "bell", "pluck"), (400, 880, 880, 380, 1, "bell", "pluck"))),
    "alert": ("Look here", "tells", "When an agent may be stuck, or its tests need a look", ((0, 740, 740, 70, 1, "tri", "pluck"), (120, 740, 740, 70, 1, "tri", "pluck"),
                                                                                            (200, 988, 988, 140, 1, "tri", "pluck"))),
    "watch": ("Someone's looking", "tells", "When a phone starts watching your screen", ((0, 659, 659, 90, .9, "tri", "pluck"), (110, 554, 554, 150, .9, "tri", "hold"))),
    "update": ("Fresh paint", "tells", "When an update of Monday is ready", ((0, 392, 784, 140, .6, "sine", "hold"), (140, 988, 988, 160, .7, "bell", "pluck"))),
    "saved": ("Paper clip", "tells", "When a file or a note is kept", ((0, 0, 0, 12, .5, "noise", "pluck"), (14, 1175, 1175, 45, .7, "sine", "pluck"))),
    "greet": ("Good morning", "tells", "With the day's first hello", ((0, 392, 392, 90, .6, "bell", "pluck"), (90, 494, 494, 90, .6, "bell", "pluck"),
                                                                    (180, 587, 587, 90, .6, "bell", "pluck"), (270, 784, 784, 280, .7, "bell", "pluck"))),
    "open": ("Drawer out", "press", "When the notch opens", ((0, 440, 660, 90, .6, "sine", "hold"),)),
    "close": ("Drawer in", "press", "When it closes", ((0, 660, 440, 90, .6, "sine", "hold"),)),
    "blip": ("Pin drop", "press", "When you press a small button", ((0, 1175, 1175, 18, .6, "sine", "pluck"),)),
    "approve": ("Stamp", "press", "When you allow something", ((0, 330, 330, 45, .8, "tri", "pluck"), (40, 988, 988, 90, .7, "bell", "pluck"))),
    "deny": ("Turned page", "press", "When you say no", ((0, 0, 0, 60, .3, "noise", "pluck"), (30, 392, 330, 90, .7, "tri", "pluck"))),
    "send": ("Paper plane", "press", "When you send words", ((0, 700, 1400, 110, .6, "sine", "hold"),)),
    "mic_on": ("Ears up", "press", "When you turn the microphone on", ((0, 523, 523, 50, .7, "sine", "pluck"), (55, 784, 784, 65, .7, "sine", "pluck"))),
    "mic_off": ("Ears down", "press", "When you turn it off", ((0, 784, 784, 50, .7, "sine", "pluck"), (55, 523, 523, 65, .7, "sine", "pluck"))),
    "peek": ("Peekaboo", "pet", "When it peeks because your mouse rests on it", ((0, 880, 880, 28, .5, "sine", "pluck"), (40, 1175, 1175, 34, .5, "sine", "pluck"))),
    "poke": ("Boop", "pet", "When you poke the pet", ((0, 620, 880, 70, .7, "sine", "pluck"),)),
    "dizzy": ("Whirl", "pet", "When you poked it too much", ((0, 500, 700, 420, .7, "wob", "hold"),)),
    "eat": ("Munch", "pet", "When it eats a file", ((0, 0, 0, 40, .4, "noise", "pluck"), (90, 0, 0, 40, .4, "noise", "pluck"), (180, 0, 0, 40, .35, "noise", "pluck"),
                                                  (180, 180, 120, 90, .6, "sine", "pluck"))),
    "hearts": ("Flutter", "pet", "When it falls in love", ((0, 784, 784, 60, .4, "bell", "pluck"), (55, 988, 988, 60, .4, "bell", "pluck"),
                                                        (110, 1175, 1175, 60, .4, "bell", "pluck"), (165, 1568, 1568, 140, .4, "bell", "pluck"))),
    "dress": ("New hat", "pet", "When you dress it", ((0, 659, 659, 60, .6, "bell", "pluck"), (60, 880, 880, 60, .6, "bell", "pluck"), (120, 1319, 1319, 150, .6, "bell", "pluck"))),
    "yawn": ("Big yawn", "pet", "When it yawns late at night", ((0, 440, 600, 170, .5, "sine", "hold"), (170, 600, 220, 330, .5, "sine", "hold"))),
}
WAVES = {"sine": math.sin, "wob": math.sin, "tri": lambda x: 2 / math.pi * math.asin(math.sin(x)),
         "bell": lambda x: (math.sin(x) + .4 * math.sin(2.76 * x) + .2 * math.sin(5.4 * x)) / 1.6}


def length_ms(key):
    return max(v[0] + v[3] for v in SOUNDS[key][3])


@functools.lru_cache(None)
def _mix(key):
    """A sound's samples, -1 to 1: its voices added up. A glide's phase runs on from sample to sample, so it has no steps in it."""
    out, rng = array("f", bytes(4 * int(RATE * length_ms(key) / 1000))), random.Random(7)
    for at, lo, hi, ms, gain, shape, decay in SOUNDS[key][3]:
        n, start, x = int(RATE * ms / 1000), int(RATE * at / 1000), 0.0
        up, down = RATE * ATTACK_MS / 1000, RATE * FADE_MS / 1000
        for i in range(min(n, len(out) - start)):
            t = i / n
            v = rng.uniform(-1, 1) if shape == "noise" else WAVES[shape](x)
            out[start + i] += v * gain * min(1.0, i / up, (n - 1 - i) / down) * (math.exp(-4 * t) if decay == "pluck" else 1.0)
            x += 2 * math.pi * (lo + (hi - lo) * ((.5 - .5 * math.cos(8 * math.pi * t)) if shape == "wob" else t)) / RATE
    top = max(1.0, max(map(abs, out)))
    return array("f", (v / top for v in out))


def wav(key, volume):
    """One of them as a WAV in memory at `volume` (0 to 1): linear, so the volume is its real loudness."""
    amp = PEAK * 32767 * min(1.0, max(0.0, float(volume)))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(array("h", (int(v * amp) for v in _mix(key))).tobytes())
    return buf.getvalue()


def listed():
    """The card "Sounds": [(a group's words, [(key, name, when)])]."""
    return [(words, [(k, s[0], s[2]) for k, s in SOUNDS.items() if s[1] == g]) for g, words in GROUPS]


if __name__ == "__main__":
    import time
    t0 = time.process_time()  # (its own computing: beside other checks the clock said 2.76 s, 2026-12-26)
    made = {k: wav(k, 1.0) for k in SOUNDS}
    took = time.process_time() - t0
    pcm = {k: array("h", w[44:]) for k, w in made.items()}
    loud = lambda key, vol: max(map(abs, array("h", wav(key, vol)[44:])))  # noqa: E731
    assert len(SOUNDS) == 28 and [len(x) for _, x in listed()] == [13, 8, 7], [len(x) for _, x in listed()]
    assert len({s[0] for s in SOUNDS.values()}) == len({s[3] for s in SOUNDS.values()}) == len(set(made.values())) == 28 and all(s[2] for s in SOUNDS.values()), \
        "28 names, 28 recipes, 28 different sounds, each saying when it plays"
    for k, w in made.items():
        assert w[:4] == b"RIFF" and len(w) == 44 + 2 * int(RATE * length_ms(k) / 1000) and length_ms(k) <= (PRESS_MS if SOUNDS[k][1] == "press" else LONGEST_MS), (k, len(w))
        assert 0.1 * 32767 < max(map(abs, pcm[k])) <= PEAK * 32767 + 1, (k, "heard, and never louder than half of full scale", max(map(abs, pcm[k])))
        assert max(abs(pcm[k][0]), abs(pcm[k][-1])) < 200, (k, "no click at its ends", pcm[k][0], pcm[k][-1])
        if not any(v[5] in ("noise", "bell") for v in SOUNDS[k][3]):  # (a glide: no step in it bigger than its highest note makes)
            step, top = max(abs(b - a) for a, b in zip(pcm[k], pcm[k][1:])), 2 * math.pi * max(max(v[1:3]) for v in SOUNDS[k][3]) / RATE
            assert step < 1.15 * top * PEAK * 32767, (k, "no click inside it", step)
    assert abs(loud("done", 1.0) / loud("done", .25) - 4) < .1 and loud("done", 0) == 0 and loud("done", 7) == loud("done", 1), "the volume is its real loudness"
    assert wav("eat", .5) == wav("eat", .5), "the same every time, its noise too"
    try:
        wav("nothing", 1)
        raise SystemExit("an unknown sound is refused")
    except KeyError:
        pass
    assert took < 2, f"all 28 in {took:.2f} s"
    print(f"ok: 28 sounds, {min(map(length_ms, SOUNDS))} to {max(map(length_ms, SOUNDS))} ms, all made in {took:.2f} s; nothing was played")
