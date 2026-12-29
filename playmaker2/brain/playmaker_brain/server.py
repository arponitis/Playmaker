"""Brain WebSocket server (stdlib socketserver, one thread per phone).

Protocol (JSON text frames):
  phone -> brain  {"type":"goal","goal":"...","observation":{...},
                   "allowlist":[...]}   (M4; narrows brain only)
Handshake (M4): X-PlayMaker-Token header required when the brain is
started with --token / PLAYMAKER_BRAIN_TOKEN (phone generates it).
  phone -> brain  {"type":"observation","observation":{...},
                   "last_result":"Clicked ..."}
  brain -> phone  {"type":"action","step":n,"action":{...},
                   "target":{...},"needs_confirm":bool}
  brain -> phone  {"type":"done","summary":...} |
                  {"type":"fail","reason":...} |
                  {"type":"ask_user","question":...}
M3 additions:
  brain -> phone  {"type":"screenshot_request","reason":...,"thin":{...}}
  phone -> brain  {"type":"screenshot","image_b64":...,"image_mime":...,
                   "observation":{...},"last_result":...}
  phone -> brain  {"type":"screenshot_unavailable","reason":...,
                   "observation":{...}}
  phone -> brain  {"type":"pause"} / {"type":"resume",
                   "observation":{...},"last_result":...}
Action/terminal messages carry "narration" (redacted, for phone TTS)
and vision accounting (vision, vision_fraction, budget flag).
Observation: {"package": "...", "elements": [compact...]} (phone) or
{"package": "...", "tree": {nested}} (raw).
"""
from __future__ import annotations

import hmac
import json
import os
import socketserver
import time
import uuid

from .agent import AgentSession, TraceRecorder
from .wsproto import OP_CLOSE, OP_PING, OP_PONG, OP_TEXT, FrameReader, \
    accept_key, encode_frame


class BrainServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, backend_factory, trace_dir=None, max_steps=25,
                 vision_factory=None, token=None,
                 trace_max_files=50, trace_max_days=14,
                 max_session_s=0):
        self.backend_factory = backend_factory
        self.vision_factory = vision_factory
        self.trace_dir = trace_dir
        self.max_steps = max_steps
        # M4 pairing: phone generates/shows the token; brain requires
        # it in the WS handshake header when configured. Unset = LAN
        # dev mode, loudly warned at startup (run_brain.py).
        self.token = token if token is not None else os.environ.get(
            "PLAYMAKER_BRAIN_TOKEN", "")
        self.trace_max_files = trace_max_files
        self.trace_max_days = trace_max_days
        self.max_session_s = max_session_s
        super().__init__(addr, _Handler)


class _Handler(socketserver.BaseRequestHandler):
    def handle(self):
        if not self._handshake():
            return
        session_id = uuid.uuid4().hex[:8]
        session = self._new_session(session_id)
        reader = FrameReader(self.rfile)
        print(f"[brain] phone connected, session {session_id}")
        try:
            while True:
                opcode, payload = reader.read_message()
                if opcode == OP_CLOSE:
                    break
                if opcode == OP_PING:
                    self._send_raw(encode_frame(payload, OP_PONG))
                    continue
                if opcode != OP_TEXT:
                    continue
                reply = self._dispatch(session, payload)
                if reply is not None:
                    self._send_json(reply)
                    if reply["type"] in ("done", "fail", "ask_user"):
                        # Keep socket open; phone may start a new goal.
                        session = self._new_session(
                            uuid.uuid4().hex[:8])
        except (ConnectionError, BrokenPipeError, OSError):
            pass
        print(f"[brain] session {session_id} disconnected")

    def _new_session(self, session_id: str) -> AgentSession:
        return AgentSession(
            backend=self.server.backend_factory(),
            vision_backend=(self.server.vision_factory()
                            if self.server.vision_factory else None),
            max_steps=self.server.max_steps,
            max_session_s=self.server.max_session_s,
            trace=TraceRecorder(self.server.trace_dir, session_id,
                                max_files=self.server.trace_max_files,
                                max_days=self.server.trace_max_days))

    def _dispatch(self, session: AgentSession, payload: bytes) -> dict | None:
        try:
            msg = json.loads(payload.decode())
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {"type": "fail", "reason": "invalid JSON from phone"}
        t0 = time.monotonic()
        if msg.get("type") == "goal":
            # Phone-supplied allowlist narrows the brain; nothing on
            # the wire can widen phone policy or disable gates (M4).
            session.allowlist = msg.get("allowlist") or []
            reply = session.start(msg.get("goal", ""),
                                  msg.get("observation") or {})
        elif msg.get("type") == "observation":
            reply = session.observe(msg.get("observation") or {},
                                    msg.get("last_result", ""))
        elif msg.get("type") == "screenshot":
            reply = session.observe_screenshot(
                msg.get("image_b64", ""), msg.get("image_mime", "image/jpeg"),
                msg.get("observation"), msg.get("last_result", ""))
        elif msg.get("type") == "screenshot_unavailable":
            reply = session.screenshot_unavailable(
                msg.get("reason", "unknown"), msg.get("observation") or {})
        elif msg.get("type") == "pause":
            reply = session.pause()
        elif msg.get("type") == "resume":
            reply = session.resume(msg.get("observation") or {},
                                   msg.get("last_result", ""))
        elif msg.get("type") == "ping":
            return {"type": "pong"}
        else:
            return {"type": "fail",
                    "reason": f"unknown message type {msg.get('type')!r}"}
        reply["brain_ms"] = round((time.monotonic() - t0) * 1000, 1)
        print(f"[brain] -> {reply['type']}"
              f" {reply.get('action', {}).get('raw', '')}"
              f" ({reply['brain_ms']}ms)")
        return reply

    # ------------------------------------------------------------- socket
    def setup(self):
        self.rfile = self.request.makefile("rb")

    def _handshake(self) -> bool:
        request_line = self.rfile.readline().decode(errors="replace")
        if "GET" not in request_line:
            return False
        headers = {}
        while True:
            line = self.rfile.readline().decode(errors="replace")
            if line in ("\r\n", "\n", ""):
                break
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        expected = getattr(self.server, "token", "")
        if expected:
            offered = headers.get("x-playmaker-token", "")
            if not hmac.compare_digest(offered, expected):
                self.request.sendall(
                    b"HTTP/1.1 401 Unauthorized\r\n\r\n")
                print("[brain] rejected connection: bad/missing token")
                return False
        key = headers.get("sec-websocket-key")
        if not key:
            self.request.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")
            return False
        resp = ("HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {accept_key(key)}\r\n\r\n")
        self.request.sendall(resp.encode())
        return True

    def _send_raw(self, data: bytes):
        self.request.sendall(data)

    def _send_json(self, obj: dict):
        self._send_raw(encode_frame(json.dumps(obj).encode()))


def serve(host: str, port: int, backend_factory, trace_dir=None,
          max_steps: int = 25, vision_factory=None, token=None,
          trace_max_files=50, trace_max_days=14,
          max_session_s=0) -> BrainServer:
    server = BrainServer((host, port), backend_factory, trace_dir,
                         max_steps, vision_factory=vision_factory,
                         token=token, trace_max_files=trace_max_files,
                         trace_max_days=trace_max_days,
                         max_session_s=max_session_s)
    print(f"[brain] listening ws://{host}:{port}/session")
    return server
