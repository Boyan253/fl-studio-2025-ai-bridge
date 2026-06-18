"""Claude's "ears": play the current pattern, capture FL's live output via
WASAPI loopback, and analyse it (tempo / key / loudness / brightness / density).

Deps: pip install soundcard librosa soundfile numpy

Run:
    set FLMCP_TRANSPORT=file
    python ears_listen.py
"""
import os, time, json
import numpy as np
os.environ.setdefault("FLMCP_TRANSPORT", "file")
import soundcard as sc
import librosa
from fl_studio_mcp.bridge_client import get_client

SR, DUR = 44100, 8.0
spk = sc.default_speaker()
loop = sc.get_microphone(spk.name, include_loopback=True)
print("loopback capture from:", spk.name)

c = get_client()
c.call("transport.start")
time.sleep(0.4)
try:
    with loop.recorder(samplerate=SR, channels=2) as r:
        data = r.record(numframes=int(SR * DUR))
finally:
    try: c.call("transport.stop")
    except Exception: pass

y = data.mean(axis=1).astype("float32")
peak = float(np.max(np.abs(y))) if len(y) else 0.0
if peak < 1e-4:
    print("SILENT -> FL is on an ASIO device; switch FL to a primary/WASAPI "
          "driver so loopback capture can hear it.")
    raise SystemExit
tempo_arr, _ = librosa.beat.beat_track(y=y, sr=SR)
chroma = librosa.feature.chroma_cqt(y=y, sr=SR).mean(axis=1)
keys = ["C","C#","D","D#","E","F","F#","G","G#","A","A#","B"]
print(json.dumps({
    "tempo_bpm": round(float(np.atleast_1d(tempo_arr)[0]), 1),
    "loudness_rms": round(float(np.sqrt(np.mean(y ** 2))), 4),
    "spectral_centroid_hz": round(float(np.mean(librosa.feature.spectral_centroid(y=y, sr=SR)))),
    "onset_count": int(len(librosa.onset.onset_detect(y=y, sr=SR))),
    "est_key_root": keys[int(np.argmax(chroma))],
}, indent=2))
