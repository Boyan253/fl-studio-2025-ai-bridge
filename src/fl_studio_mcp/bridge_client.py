"""
Thread-safe TCP client that talks to the FL Studio bridge script.

Owns a single persistent connection; serializes calls through a lock so the
MCP server's async tools can hit it concurrently without corrupting the frame
stream. Automatic lazy-reconnect. Sync API (MCP tools already run in worker
threads under `anyio.to_thread.run_sync`).
"""

from __future__ import annotations

import itertools
import json
import logging
import os
import socket
import threading
import time
from pathlib import Path
from typing import Any

from .protocol import HOST, PORT, RPCError, pack, read_frame

log = logging.getLogger("fl_studio_mcp.bridge")


class BridgeClient:
    def __init__(self, host: str = HOST, port: int = PORT, timeout: float = 10.0):
        self.host = host
        self.port = port
        self.timeout = timeout
        self._sock: socket.socket | None = None
        self._lock = threading.Lock()
        self._ids = itertools.count(1)

    # ---- connection lifecycle -------------------------------------------------
    def _connect(self) -> socket.socket:
        s = socket.create_connection((self.host, self.port), timeout=self.timeout)
        s.settimeout(self.timeout)
        return s

    def _ensure(self) -> socket.socket:
        if self._sock is None:
            self._sock = self._connect()
        return self._sock

    def close(self) -> None:
        with self._lock:
            if self._sock is not None:
                try:
                    self._sock.close()
                except OSError:
                    pass
                self._sock = None

    def is_connected(self) -> bool:
        return self._sock is not None

    # ---- request/response -----------------------------------------------------
    def call(self, action: str, **params: Any) -> Any:
        req_id = next(self._ids)
        envelope = {"id": req_id, "action": action, "params": params}
        frame = pack(envelope)
        with self._lock:
            last_err: Exception | None = None
            for attempt in (1, 2):
                try:
                    sock = self._ensure()
                    sock.sendall(frame)
                    # drain async notifications until we see our response id
                    deadline = time.monotonic() + self.timeout
                    while True:
                        if time.monotonic() > deadline:
                            raise TimeoutError(f"no response for action={action}")
                        resp = read_frame(sock)
                        if resp.get("id") == req_id:
                            break
                        # ignore push notifications for now (future: dispatch)
                    if resp.get("ok"):
                        return resp.get("result")
                    raise RPCError(action=action, message=str(resp.get("error") or "unknown error"))
                except (ConnectionError, OSError, TimeoutError) as e:
                    last_err = e
                    log.warning("bridge call %s attempt %d failed: %s", action, attempt, e)
                    if self._sock is not None:
                        try:
                            self._sock.close()
                        except OSError:
                            pass
                        self._sock = None
                    if attempt == 2:
                        break
            raise RPCError(action=action, message=f"bridge unavailable: {last_err}")

    # ---- convenience ----------------------------------------------------------
    def ping(self) -> dict:
        return self.call("meta.ping")


def _default_rpc_dir() -> Path:
    env = os.environ.get("FLMCP_RPC_DIR")
    if env:
        return Path(env)
    return (Path.home() / "Documents" / "Image-Line" / "FL Studio" / "Settings"
            / "Hardware" / "fLMCP Bridge")


class FileBridgeClient:
    """File-based transport for FL builds whose sub-interpreter blocks sockets
    (e.g. FL Studio 2025 build 25.2.5). Writes ``<id>.req.json`` atomically and
    polls for ``<id>.resp.json``, which the FL script produces from OnIdle.
    Same ``call()`` contract as :class:`BridgeClient`."""

    def __init__(self, rpc_dir: Path | None = None, timeout: float = 10.0):
        self.rpc_dir = Path(rpc_dir) if rpc_dir else _default_rpc_dir()
        self.timeout = timeout
        self._lock = threading.Lock()
        # time-seeded so request ids strictly increase across separate runs;
        # the FL side re-processes only when the id changes (it cannot delete
        # files, so a reset-to-1 counter would look "already handled").
        self._ids = itertools.count(int(time.time() * 1000))
        self._req = self.rpc_dir / "rpc_request.json"
        self._resp = self.rpc_dir / "rpc_response.json"
        self._midi = None  # lazy MIDI-out used to "wake" FL
        self._midi_hint = os.environ.get("FLMCP_MIDI_PORT", "loopMIDI")

    def _wake(self) -> None:
        """FL 2025 never calls OnIdle, but DOES fire OnMidiIn on incoming MIDI;
        the FL script pumps file-RPC from there. Nudge it with a tiny note."""
        try:
            if self._midi is None:
                import rtmidi
                mo = rtmidi.MidiOut()
                ports = mo.get_ports()
                idx = next((i for i, p in enumerate(ports)
                            if self._midi_hint.lower() in p.lower()), None)
                if idx is None:
                    self._midi = False
                    return
                mo.open_port(idx)
                self._midi = mo
            if self._midi:
                self._midi.send_message([0x90, 60, 1])   # note on (vel 1)
                self._midi.send_message([0x80, 60, 0])    # note off
        except Exception:
            self._midi = False

    def call(self, action: str, **params: Any) -> Any:
        req_id = next(self._ids)
        envelope = {"id": req_id, "action": action, "params": params}
        with self._lock:
            tmp = self.rpc_dir / "rpc_request.tmp"
            try:
                tmp.write_text(json.dumps(envelope, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, self._req)   # atomic on the server side
            except OSError as e:
                raise RPCError(action=action, message=f"file-RPC write failed: {e}")
            self._wake()
            deadline = time.monotonic() + self.timeout
            while True:
                try:
                    raw = self._resp.read_text(encoding="utf-8")
                    if raw.strip():
                        data = json.loads(raw)
                        if data.get("id") == req_id:
                            if data.get("ok"):
                                return data.get("result")
                            raise RPCError(action=action,
                                           message=str(data.get("error") or "unknown error"))
                except (ValueError, OSError):
                    pass
                if time.monotonic() > deadline:
                    raise RPCError(action=action,
                                   message="bridge unavailable (file-RPC timeout; is FL open with 'fLMCP Bridge' enabled?)")
                self._wake()          # keep nudging in case a note was missed
                time.sleep(0.05)

    def ping(self) -> dict:
        return self.call("meta.ping")

    def is_connected(self) -> bool:
        return self.rpc_dir.exists()

    def close(self) -> None:
        pass


_singleton = None
_singleton_lock = threading.Lock()


def get_client():
    global _singleton
    with _singleton_lock:
        if _singleton is None:
            if os.environ.get("FLMCP_TRANSPORT", "tcp").lower() == "file":
                log.info("using file-RPC transport (FLMCP_TRANSPORT=file)")
                _singleton = FileBridgeClient()
            else:
                _singleton = BridgeClient()
        return _singleton
