# FL Studio 2025 (build 25.2.5) — why the bridge can't run, and what was changed

**TL;DR:** On **FL Studio 2025, build 25.2.5** (Windows, "MIDI scripting version
40"), control-surface scripts run in a CPython **sub-interpreter that blocks
threads, sockets, and most `os` filesystem ops** — and, decisively, **`OnIdle`
is never called**. Because the bridge pumps all I/O from `OnIdle`, no transport
(TCP *or* file) can work on this build. This doc records the full diagnosis and
the changes made (threadless socket + file-RPC transport) which make the bridge
correct for builds that *do* call `OnIdle`.

Reproduced end-to-end on a clean FL Studio 2025 trial, 2026-06-18.

## What the sub-interpreter blocks (each verified from `View > Script output`)

Creating the bridge's TCP server fails three different ways as you remove each
blocker — all with the tell-tale *"returned NULL without setting an exception"*
(C slot-wrappers unusable in this sub-interpreter):

| Operation | Error |
|-----------|-------|
| daemon thread | `RuntimeError: daemon threads are disabled in this (sub)interpreter` |
| any thread | `SystemError: <built-in function start_new_thread> returned NULL ...` |
| socket | `<slot wrapper '__init__' of '_socket.socket' objects> returned NULL ...` |
| `os.mkdir` | `<built-in function mkdir> returned NULL ...` |
| `os.unlink` | silently fails (file remains) |
| directory listing (`glob`) | silently returns nothing |

**What still works:** plain file `open()` **read and write** (verified with a
write-then-read-back probe: `write+read OK = 'hello'`).

## The decisive blocker: `OnIdle` never fires

After making the script load cleanly (no thread/socket errors) and confirming
file read/write work, a heartbeat (`OnIdle alive tick=…`, logged on the very
first tick) **never appeared** — even with FL focused and the settings dialog
closed. So **FL 2025 build 25.2.5 does not call `OnIdle` for this control
script.**

This is fatal: a control script with no threads, no sockets, and no `OnIdle`
has **no mechanism to do any periodic/background work** — it can only react to
event callbacks. The bridge's whole model (pump a queue/socket/file from
`OnIdle`) cannot run here.

## Changes in this branch

1. **Threadless server.** Replaced the background server *thread* with a
   non-blocking socket pumped from `OnIdle` (`_open_listener` + `_accept_new_clients`
   + `_pump_clients`). Fixes the daemon/`start_new_thread` crashes and makes
   `OnInit` degrade gracefully if the socket can't be created.
2. **File-RPC transport (no sockets/threads/mkdir/rename/unlink/glob).** Two
   fixed files in the existing script dir — the server writes `rpc_request.json`
   (atomic temp+rename, server side), FL writes `rpc_response.json`; requests
   carry a strictly-increasing id, processed when the id changes. FL only uses
   `read()`/`write()`. Server side: `FileBridgeClient`, selected with
   `FLMCP_TRANSPORT=file` (TCP stays the default); `FLMCP_RPC_DIR` overrides the
   path.

Both transports are pumped from `OnIdle`, so on build 25.2.5 they still can't
run — but they are correct for any build that calls `OnIdle`, and the file path
is the only viable transport on builds that sandbox sockets.

## What works vs. what's blocked on build 25.2.5 (with the MIDI-wake transport)

With file-RPC + MIDI-wake (OnMidiIn pumps requests), the bridge is **functional**:
- ✅ Reads: project / transport / channels / mixer / patterns
- ✅ Writes: tempo, channel **step sequencer** (drums + on/off notes), mixer, etc.
- ✅ "Ears": play a pattern + WASAPI-loopback capture + librosa analysis (external)
- ✅ **Pitched/melodic notes via RECORDING**: arm recording (`transport.record`)
  and call `channels.triggerNote` to "perform" notes — FL records them into the
  piano roll. Good for sparse phrases; dense patterns out-run file-RPC latency.
- ✅ **Exact piano-roll note editing via the *baked-pyscript* route** (see below).
- ✅ **Playlist clip placement via `globalTransport` edit commands** (see below).
- ⚠️ **Pyscript file I/O is genuinely sealed.** The controller can't write the
  *"Piano roll scripts"* folder via the normal path, and — confirmed by a
  write-probe — a piano-roll **pyscript cannot do file I/O at all** (sandboxed
  to `flpianoroll`; network and file I/O both disabled). So you can't hand notes
  to a pyscript *through a file*. The fix is to **bake the notes into the
  pyscript's source** before deploying it — no I/O needed (see below).

Net on build 25.2.5: reads + transport/mixer control + step-sequencer beats +
tempo + note recording + audio analysis + **exact note editing** + **playlist
clip placement** all work. The full producer loop (compose → arrange → listen)
is achievable bridge-side.

## Breakthrough 1 — `meta.exec`: run *any* FL API from the bridge

The bridge originally exposed ~159 hand-written handlers. Adding one handler,
**`meta.exec`**, that `exec()`s a code string in the live controller interpreter
(capturing `print` output) unlocks **all ~250 functions** FL exposes to MIDI
scripting — not just the wrapped subset. This is both an escape hatch for new
features and the introspection tool used to map the API below. It is the single
highest-leverage addition: anything FL's `transport`/`playlist`/`arrangement`/
`channels`/`patterns`/`ui`/`general` modules can do is now callable remotely.

## Breakthrough 2 — exact piano-roll editing (baked pyscript)

Since a pyscript can't read a file, the bridge **generates the pyscript with the
notes baked into its source** (`BAKED = [(midi, beat, len, vel), …]`), deploys it
to *"Piano roll scripts"*, and runs it with the **"run last script" hotkey
(Ctrl+Alt+Y)**. `flpianoroll` note manipulation needs no I/O, so it runs fine.
Wrapped as `producer.pianoroll_apply(client, notes, op="replace"|"add", channel)`.
Verified: a 4-note A-minor melody and a 6-note 808 bassline written exactly.

## Breakthrough 3 — playlist clip placement (the "impossible" one)

FL exposes **no** `placePattern`/`addClip` (confirmed by enumerating every
function in `playlist` (42) and `arrangement` (12) — see proof below), and
`ui.copy/cut/paste` do **not** touch playlist clips (a time-range `cut` leaves
the source clip in place). **But `transport.globalTransport()` with the FL
edit-command constants does drive the playlist clipboard:**

| constant | value | effect |
|----------|-------|--------|
| `midi.FPT_Cut`    | 50 | cut selected timeline range |
| `midi.FPT_Copy`   | 51 | copy clips in the selected range to clipboard |
| `midi.FPT_Paste`  | 52 | **paste clipboard at the playhead** |
| `midi.FPT_Insert` | 53 | insert from clipboard |
| `midi.FPT_Delete` | 54 | delete |

Recipe (verified — a new clip appears): focus the playlist
(`ui.showWindow(midi.widPlaylist)`), set a time selection
(`arrangement.selectionSet(startTick, endTick)`), `globalTransport(FPT_Copy, 1)`,
move the playhead (`transport.setSongPos(tick, midi.SONGLENGTH_ABSTICKS)`), then
`globalTransport(FPT_Paste, 1)`. **Time is precisely controllable via the
playhead; the destination track follows FL's internal paste anchor** (it is *not*
set by `playlist.selectTrack` or the mouse position). For exact per-track layout,
seed clips with a paint drag or `record_performance`, then replicate along the
timeline with copy/paste. Wrapped as `producer.copy_clip_range` /
`paste_clips_at` / `duplicate_clip_range`.

A deeper, riskier API also exists: `general.processRECEvent` with the
`REC_Pat_Clip` / `REC_PLClip_First..Last` / `REC_Pat_Block` event-ID ranges is
FL's internal clip representation (used for undo/automation); left unwrapped
because the value encoding is undocumented and easy to corrupt a project with.

## Reloading the script without restarting FL

FL 2025's wrench menu has only *Edit script* / *Explore script folder* — **no
"Reload script"**, and toggling the controller's *Enable* re-runs `OnInit` on the
**cached** module (does not re-read the file). The working reload: open the
**Controller type** dropdown and **re-select the script** — that re-execs the
`.py` from disk. (Type-ahead jumps per-keystroke, so the script must be picked
from the list, not typed.)

## Setup gotchas worth documenting for users
- The bridge script appears in the **Controller type** dropdown under a
  **"Scripts"** section near the **top** — not alphabetically with the built-in
  controllers.
- With no hardware MIDI device, install **loopMIDI** and add a port so FL has an
  input to bind the script to (FL auto-detects it).
- New controller scripts are scanned only at **FL startup** ("Update MIDI
  scripts" does not pick them up); re-selecting a controller type re-execs the
  script file from disk.
- The controller-type assignment for a virtual loopMIDI port is **not persisted**
  across FL restarts.

## Environment
- FL Studio 2025, **build 25.2.5** (trial), Windows 11, "MIDI scripting version 40"
- loopMIDI virtual port; bridge at `…\Settings\Hardware\fLMCP Bridge\`

## Proof — full enumerated API surface (via `meta.exec` `dir()`)

This is the *complete* function list FL 2025 build 25.2.5 exposes (so claims of
"no clip API" are verifiable, not assertions). Captured live.

```
playlist (42): deselectAll, getDisplayZone, getLiveBlockColor, getLiveBlockStatus,
  getLiveLoopMode, getLivePosSnap, getLiveStatus, getLiveTrigSnap, getLiveTriggerMode,
  getPerformanceModeState, getSongStartTickPos, getTrackActivityLevel,
  getTrackActivityLevelVis, getTrackColor, getTrackName, getVisTimeBar, getVisTimeStep,
  getVisTimeTick, incLiveLoopMode, incLivePosSnap, incLiveTrigMode, incLiveTrigSnap,
  isTrackMuteLock, isTrackMuted, isTrackSelected, isTrackSolo, liveBlockNumToTime,
  liveDisplayZone, liveTimeToBlockNum, lockDisplayZone, muteTrack, muteTrackLock,
  refreshLiveClips, scrollTo, selectAll, selectTool, selectTrack, setTrackColor,
  setTrackName, soloTrack, trackCount, triggerLiveClip
  --> NO placePattern/addClip/insertClip. Track ops + Performance-mode + view only.

arrangement (12): addAutoTimeMarker, currentTime, currentTimeHint, getMarkerName,
  jumpToMarker, liveSelection, liveSelectionStart, selectionClear, selectionEnd,
  selectionIsActive, selectionSet, selectionStart
  --> markers + TIME selection only (no track dimension, no clip creation).

ui (71): incl. copy, cut, paste, insert, delete, showWindow, setFocused, getFocused,
  getFocusedFormCaption, up/down/left/right, enter/escape/yes/no, snapMode, …
  --> copy/cut/paste are generic-focus commands; they do NOT act on playlist clips.

transport (20): incl. globalTransport (<-- the clip route via FPT_*), setSongPos,
  getSongPos, getLoopMode, setLoopMode, record, start, stop, getSongLength, …
patterns (27): incl. jumpToPattern, selectPattern, clonePattern, movePattern,
  getPatternName, patternCount, …
channels (52): incl. setGridBit, midiNoteOn, showEditor, selectChannel,
  getChannelType, processRECEvent, …
general (30): incl. processRECEvent (<-- deep clip route via REC_* ids), undo,
  saveUndo, getRecPPQ, …

Key constants: FPT_Cut=50 FPT_Copy=51 FPT_Paste=52 FPT_Insert=53 FPT_Delete=54 ;
  widPlaylist=2 widPianoRoll=3 ; SONGLENGTH_ABSTICKS=2 ;
  REC_Pat_Clip=1342197760  REC_PLClip_First..Last=0..1610612735  REC_Pat_Block=1610612736
```

**Conclusion:** there is no direct "place a pattern clip at bar X" function, but
clip placement is nonetheless achievable bridge-side through `globalTransport`'s
edit commands (verified), and every other production task (compose, drums,
arrange, listen) has a working path. The producer helpers in
`src/fl_studio_mcp/producer.py` wrap all of this.
