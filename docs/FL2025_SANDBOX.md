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
  piano roll. This is the working way to insert pitched content on this build.
- ❌ **`pianoroll.*` (script note editing) is impossible here.** The controller
  can't write the *"Piano roll scripts"* folder (`SystemError: _io.FileIO
  returned NULL`), and — confirmed by a write-probe — a piano-roll **pyscript
  cannot do file I/O at all** (sandboxed to `flpianoroll` only; network is
  documented as disabled, and file I/O is too). So the controller↔pyscript file
  handoff has no channel. Re-routing the handoff to the Hardware folder fixes the
  controller's write, but the pyscript still can't read it.
- ❌ **`playlist.placePattern` is impossible here** — FL's public scripting API
  does not expose clip placement. Arrange via **computer-use (GUI drag)** or
  **song-mode recording** instead.

Net on build 25.2.5: reads + transport/mixer control + step-sequencer beats +
tempo + note **recording** + audio analysis all work. The two unreachable items
are *specific scripting APIs* (pyscript file I/O, playlist clip placement) that
FL seals by design — the underlying goals (pitched notes, arrangement) remain
reachable via recording and computer-use.

## Remaining avenue (untested)

The only callbacks that might still fire on this build are event-driven ones
(`OnMidiMsg`, `OnRefresh`, …). A possible path: pump file-RPC from `OnMidiMsg`
and have the MCP server send a MIDI byte to the loopMIDI port to "wake" the
script after writing a request. This needs confirmation that `OnMidiMsg` fires
on 25.2.5, and a MIDI-out dependency on the server side. Filed as the next step.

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
