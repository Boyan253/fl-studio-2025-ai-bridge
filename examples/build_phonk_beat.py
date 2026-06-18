"""Build a phonk step-sequencer beat in FL Studio via the file-RPC bridge.

Prereqs: FL Studio 2025 open with the 'fLMCP Bridge' controller enabled on a
loopMIDI port, and your channels set up (e.g. kick/clap/hat/snare/bass).

Run:
    set FLMCP_TRANSPORT=file
    python build_phonk_beat.py
"""
import os
os.environ.setdefault("FLMCP_TRANSPORT", "file")
from fl_studio_mcp.bridge_client import get_client

# channel indices in your Channel Rack — adjust to your project
KICK, CLAP, HAT, SNARE, BASS = 0, 1, 2, 3, 4

c = get_client()
print("ping ok:", c.call("meta.ping").get("ok"))

pat = c.call("patterns.create", name="Phonk Beat")
patidx = pat["index"]

def seq(idx, steps):
    return c.call("channels.setStepSequence", index=idx, steps=steps, pattern=patidx)

# 16-step half-time phonk groove
seq(KICK,  [1,0,0,0, 0,0,1,0, 0,0,1,0, 0,0,1,0])
seq(SNARE, [0,0,0,0, 0,0,0,0, 1,0,0,0, 0,0,0,0])
seq(CLAP,  [0,0,0,0, 0,0,0,0, 1,0,0,0, 0,0,0,0])
seq(HAT,   [1,0,1,0, 1,0,1,0, 1,0,1,0, 1,0,1,1])
seq(BASS,  [1,0,0,0, 0,0,0,0, 1,0,0,0, 0,0,1,0])

c.call("transport.setTempo", bpm=88)
print("done -> pattern", patidx)
