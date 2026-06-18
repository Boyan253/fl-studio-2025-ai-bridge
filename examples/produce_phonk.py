"""End-to-end producer demo: build + arrange a phonk beat purely via the bridge.

Run with FL Studio 2025 open, the fLMCP Bridge enabled, and a project whose
channel rack has (at least) a kick/clap/hihat/snare + a bass generator.

    set FLMCP_TRANSPORT=file
    .\.venv\Scripts\python.exe examples\produce_phonk.py

What it shows (every step is bridge-driven, no DAW knowledge required):
  1. fl_exec      -> set a halftime phonk drum grid on the step sequencer
  2. pianoroll_apply -> bake an exact 808 bassline into the bass channel
  3. (arrangement)-> replicate the loop along the playlist timeline

The drum/bass channel indices below match a typical phonk kit; adjust to taste.
"""
import os

os.environ.setdefault("FLMCP_TRANSPORT", "file")

from fl_studio_mcp.bridge_client import get_client
from fl_studio_mcp import producer as P

KICK, CLAP, HIHAT, SNARE, BASS = 0, 1, 2, 3, 4
PATTERN = 1

c = get_client()
assert c.call("meta.ping").get("ok"), "bridge not responding"

# 1) Halftime phonk drums on the step sequencer (16 steps = 1 bar) ------------
P.fl_exec(c, f"""
import channels, patterns
patterns.jumpToPattern({PATTERN})
def grid(ch, steps):
    for s in range(16):
        channels.setGridBit(ch, s, 1 if s in steps else 0)
grid({KICK},  [0, 3, 6, 10])               # syncopated kick
grid({CLAP},  [4, 12])                      # backbeat
grid({HIHAT}, [0,2,4,6,8,10,12,14,15])      # 8ths + a 16th push
grid({SNARE}, [8])                          # halftime accent on beat 3
""")

# 2) Dark A-minor 808 bassline, sample-accurate, on the bass channel ----------
#    (midi, start_beat, length_beats, velocity 0..1)
bass = [(33, 0, 1.0, 1.0), (33, 1, 0.5, 0.9), (36, 1.5, 0.5, 0.9),
        (33, 2, 1.0, 1.0), (31, 3, 0.5, 0.9), (28, 3.5, 0.5, 0.85)]
print(P.pianoroll_apply(c, bass, op="replace", channel=BASS))

# 3) Arrange: once you've seeded a clip on the timeline (paint/record), the
#    loop can be replicated along the playlist with the cracked clip ops:
#       P.duplicate_clip_range(c, start_bar=1, end_bar=2, dest_bars=range(2, 9))
#    Time is playhead-accurate; see docs/FL2025_SANDBOX.md for track caveats.

print("phonk loop built (drums + 808). Play it, or arrange across the playlist.")
