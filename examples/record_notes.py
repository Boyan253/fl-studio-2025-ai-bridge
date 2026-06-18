"""Record pitched notes into FL's piano roll via the bridge.

On FL 2025 the piano-roll file-staging path is sandbox-blocked, but you can
still write notes by *recording* a performance: arm recording, then trigger
notes with channels.triggerNote — FL records them into the pattern.

One-time setup: hit FL's record button once, choose "Notes and automation",
and tick "Don't ask this in the future" so transport.record won't block.

Run:
    set FLMCP_TRANSPORT=file
    python record_notes.py
"""
import os, time
os.environ.setdefault("FLMCP_TRANSPORT", "file")
from fl_studio_mcp.bridge_client import get_client

CHANNEL = 4          # the (melodic) channel to record into
BPM = 88
NOTES = [33, 33, 40, 36, 33, 40, 28, 33]   # a simple A-minor bassline (MIDI numbers)

c = get_client()
c.call("channels.select", index=CHANNEL)

# transport.record is a toggle — make sure it ends up ON
rec = c.call("transport.record")
if not rec.get("is_recording"):
    rec = c.call("transport.record")
c.call("transport.start")
time.sleep(0.3)

beat = 60.0 / BPM
for n in NOTES:
    c.call("channels.triggerNote", index=CHANNEL, note=n, velocity=110)
    time.sleep(beat * 0.45)
    c.call("channels.triggerNote", index=CHANNEL, note=n, velocity=0)  # note off
    time.sleep(beat * 0.10)

c.call("transport.stop")
c.call("transport.record")   # toggle recording off
print("recorded", len(NOTES), "notes into channel", CHANNEL)
