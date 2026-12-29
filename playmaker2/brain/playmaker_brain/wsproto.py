"""Minimal RFC 6455 WebSocket framing (stdlib only).

Server side for the brain; client helpers for tests. Text frames, ping/
pong, close, fragmentation on receive. No TLS (LAN transport; M4 adds shared-token
pairing, wss remains future work), no permessage-deflate.
"""
from __future__ import annotations

import base64
import hashlib
import os
import socket
import struct

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
OP_TEXT, OP_CLOSE, OP_PING, OP_PONG = 0x1, 0x8, 0x9, 0xA


def accept_key(client_key: str) -> str:
    digest = hashlib.sha1((client_key + GUID).encode()).digest()
    return base64.b64encode(digest).decode()


def encode_frame(payload: bytes, opcode: int = OP_TEXT,
                 mask: bool = False) -> bytes:
    header = bytearray([0x80 | opcode])
    mask_bit = 0x80 if mask else 0
    n = len(payload)
    if n < 126:
        header.append(mask_bit | n)
    elif n < 65536:
        header.append(mask_bit | 126)
        header += struct.pack(">H", n)
    else:
        header.append(mask_bit | 127)
        header += struct.pack(">Q", n)
    if mask:
        key = os.urandom(4)
        header += key
        payload = bytes(b ^ key[i % 4] for i, b in enumerate(payload))
    return bytes(header) + payload


class FrameReader:
    """Incremental frame parser over a socket file object."""

    def __init__(self, rfile):
        self.rfile = rfile
        self._frag = bytearray()
        self._frag_opcode: int | None = None

    def _read_exact(self, n: int) -> bytes:
        data = self.rfile.read(n)
        if data is None or len(data) < n:
            raise ConnectionError("socket closed mid-frame")
        return data

    def read_message(self) -> tuple[int, bytes]:
        """Returns (opcode, payload) for a complete message."""
        while True:
            b0, b1 = self._read_exact(2)
            fin = bool(b0 & 0x80)
            opcode = b0 & 0x0F
            masked = bool(b1 & 0x80)
            length = b1 & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._read_exact(8))[0]
            mask_key = self._read_exact(4) if masked else None
            payload = self._read_exact(length) if length else b""
            if mask_key:
                payload = bytes(b ^ mask_key[i % 4]
                                for i, b in enumerate(payload))
            if opcode in (OP_CLOSE, OP_PING, OP_PONG):
                return opcode, payload
            if opcode != 0:  # new data frame
                self._frag = bytearray(payload)
                self._frag_opcode = opcode
            else:            # continuation
                self._frag += payload
            if fin:
                return self._frag_opcode or OP_TEXT, bytes(self._frag)


def client_handshake(sock: socket.socket, host: str, port: int,
                     path: str = "/session",
                     token: str | None = None) -> FrameReader:
    """Client upgrade request (used by tests / simulated phone)."""
    key = base64.b64encode(os.urandom(16)).decode()
    auth = f"X-PlayMaker-Token: {token}\r\n" if token else ""
    req = (f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\n"
           "Upgrade: websocket\r\nConnection: Upgrade\r\n"
           f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
           f"{auth}\r\n")
    sock.sendall(req.encode())
    rfile = sock.makefile("rb")
    status = rfile.readline().decode(errors="replace")
    if "101" not in status:
        raise ConnectionError(f"handshake failed: {status.strip()}")
    while True:
        line = rfile.readline()
        if line in (b"\r\n", b"\n", b""):
            break
    return FrameReader(rfile)
