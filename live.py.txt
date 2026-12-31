#!/usr/bin/env python3
"""Gemini Live client for the Telegram bot (stdlib only, no websockets lib).

Reads GEMINI_API_KEY from the environment; never hard-code it.

the owner's rule: always the newest free Live model first; when its free
quota is exhausted (or setup fails), fall back ONLY one version older.

Usage:
  python3 live.py --text 'سلام' --out /tmp/reply.ogg
  python3 live.py --audio-in /tmp/voice.ogg --out /tmp/reply.ogg
"""
import argparse
import base64
import hashlib
import json
import os
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import urllib.parse


HOST = "generativelanguage.googleapis.com"
WS_PATH = ("/ws/google.ai.generativelanguage.v1beta."
           "GenerativeService.BidiGenerateContent")
# Newest free Live model first; exactly one version older as fallback.
DEFAULT_MODEL = "gemini-4-live"
FALLBACK_MODELS = ["gemini-3-live"]
DEFAULT_VOICE = "Kore"
SYSTEM_INSTRUCTION = (
    "تو دستیار فارسی‌زبان کاربر هستی. همیشه فارسی، گرم، کوتاه و "
    "طبیعی جواب بده. اگر کاربر ویس فرستاد، جواب را صوتی و محاوره‌ای بده.")


class LiveError(RuntimeError):
    def __init__(self, message, stage=""):
        super().__init__(message)
        self.stage = stage


def _connect_tls(timeout=30):
    """Open TLS to HOST, honouring the https_proxy CONNECT tunnel."""
    proxy = (os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
             or "").strip()
    if proxy:
        p = urllib.parse.urlparse(proxy)
        sock = socket.create_connection((p.hostname, p.port or 3128),
                                        timeout=timeout)
        req = [f"CONNECT {HOST}:443 HTTP/1.1", f"Host: {HOST}:443"]
        if p.username:
            cred = f"{urllib.parse.unquote(p.username)}:" \
                   f"{urllib.parse.unquote(p.password or '')}"
            req.append("Proxy-Authorization: Basic "
                       + base64.b64encode(cred.encode()).decode())
        sock.sendall(("\r\n".join(req) + "\r\n\r\n").encode())
        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = sock.recv(4096)
            if not chunk:
                raise LiveError("proxy CONNECT closed early", "connect")
            resp += chunk
        status = resp.split(b"\r\n", 1)[0].decode("iso-8859-1", "replace")
        if " 200" not in status:
            raise LiveError(f"proxy CONNECT failed: {status}", "connect")
    else:
        sock = socket.create_connection((HOST, 443), timeout=timeout)
    cafile = os.environ.get("SSL_CERT_FILE") or None
    ctx = ssl.create_default_context(cafile=cafile)
    return ctx.wrap_socket(sock, server_hostname=HOST)


class WebSocket:
    """Minimal RFC 6455 client: text/binary, fragmentation, ping/pong."""

    def __init__(self, timeout=60):
        self.sock = _connect_tls(timeout=timeout)
        self.sock.settimeout(timeout)
        self.buf = b""
        key = base64.b64encode(os.urandom(16)).decode()
        surrogate = (os.environ.get("GEMINI_API_KEY") or "").strip()
        req = (
            f"GET {WS_PATH} HTTP/1.1\r\n"
            f"Host: {HOST}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            f"x-goog-api-key: {surrogate}\r\n"
            "\r\n")
        self.sock.sendall(req.encode())
        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise LiveError("websocket handshake closed early", "setup")
            resp += chunk
        head, _, rest = resp.partition(b"\r\n\r\n")
        status = head.split(b"\r\n", 1)[0].decode("iso-8859-1", "replace")
        if " 101" not in status:
            body = (rest + self._drain()).decode("utf-8", "replace")[:500]
            raise LiveError(f"websocket handshake failed: {status} {body}",
                            "setup")
        self.buf = rest

    def _drain(self):
        self.sock.settimeout(2)
        out = b""
        try:
            while True:
                chunk = self.sock.recv(4096)
                if not chunk:
                    break
                out += chunk
        except Exception:
            pass
        return out

    def _read_exact(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise LiveError("websocket closed by server", "recv")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send_text(self, text):
        self._send_frame(0x1, text.encode("utf-8"))

    def _send_frame(self, opcode, payload):
        mask = os.urandom(4)
        header = bytearray([0x80 | opcode])
        n = len(payload)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", n)
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def recv_message(self):
        """Return (opcode, payload) for one complete data message."""
        payload = b""
        msg_opcode = None
        while True:
            b0, b1 = self._read_exact(2)
            fin = b0 & 0x80
            opcode = b0 & 0x0F
            masked = b1 & 0x80
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read_exact(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read_exact(8))[0]
            mask = self._read_exact(4) if masked else None
            data = self._read_exact(n) if n else b""
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if opcode == 0x9:      # ping -> pong
                self._send_frame(0xA, data)
                continue
            if opcode == 0x8:      # close
                code = struct.unpack(">H", data[:2])[0] if len(data) >= 2 else 0
                reason = data[2:].decode("utf-8", "replace")
                raise LiveError(f"websocket closed {code}: {reason}", "recv")
            if opcode in (0x1, 0x2):
                msg_opcode = opcode
                payload = data
            elif opcode == 0x0:    # continuation
                payload += data
            if fin:
                return msg_opcode, payload

    def close(self):
        try:
            self._send_frame(0x8, b"")
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


def pcm_to_wav(pcm: bytes, rate: int = 24000) -> bytes:
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF", 36 + len(pcm), b"WAVE", b"fmt ", 16, 1, 1,
        rate, rate * 2, 2, 16, b"data", len(pcm))
    return header + pcm


def audio_in_to_pcm16k(path: str) -> bytes:
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", path,
         "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
        capture_output=True)
    if proc.returncode != 0:
        raise LiveError("ffmpeg audio-in conversion failed: "
                        + proc.stderr.decode("utf-8", "replace")[:300])
    return proc.stdout


def run_turn(model, voice, text=None, pcm16k=None, timeout=90):
    """One Live turn; returns (pcm24k_bytes, transcript)."""
    ws = WebSocket(timeout=timeout)
    try:
        ws.send_text(json.dumps({"setup": {
            "model": f"models/{model}",
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {"voiceConfig": {
                    "prebuiltVoiceConfig": {"voiceName": voice}}},
            },
            "systemInstruction": {"parts": [{"text": SYSTEM_INSTRUCTION}]},
            "outputAudioTranscription": {},
            "inputAudioTranscription": {},
        }}))
        # Wait for setupComplete.
        while True:
            _, payload = ws.recv_message()
            msg = json.loads(payload.decode("utf-8", "replace"))
            if "setupComplete" in msg:
                break
            if "error" in msg:
                raise LiveError(f"Live setup error [{model}]: "
                                f"{json.dumps(msg['error'])[:500]}", "setup")
        if text is not None:
            ws.send_text(json.dumps({"clientContent": {
                "turns": [{"role": "user", "parts": [{"text": text}]}],
                "turnComplete": True}}))
        else:
            for i in range(0, len(pcm16k), 6400):  # 200ms chunks
                ws.send_text(json.dumps({"realtimeInput": {"mediaChunks": [{
                    "mimeType": "audio/pcm;rate=16000",
                    "data": base64.b64encode(pcm16k[i:i + 6400]).decode(),
                }]}}))
            ws.send_text(json.dumps(
                {"realtimeInput": {"audioStreamEnd": True}}))
        audio = bytearray()
        transcript = ""
        while True:
            _, payload = ws.recv_message()
            msg = json.loads(payload.decode("utf-8", "replace"))
            if "error" in msg:
                raise LiveError(f"Live error [{model}]: "
                                f"{json.dumps(msg['error'])[:500]}", "turn")
            sc = msg.get("serverContent") or {}
            for part in ((sc.get("modelTurn") or {}).get("parts") or []):
                inline = part.get("inlineData") or part.get("inline_data")
                if inline and inline.get("data"):
                    audio += base64.b64decode(inline["data"])
                if part.get("text"):
                    transcript += part["text"]
            ot = sc.get("outputTranscription") or {}
            if ot.get("text"):
                transcript += ot["text"]
            if sc.get("turnComplete"):
                break
        if not audio:
            raise LiveError(f"Live returned no audio [{model}]", "turn")
        return bytes(audio), transcript.strip()
    finally:
        ws.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Gemini Live voice turn")
    parser.add_argument("--text")
    parser.add_argument("--audio-in")
    parser.add_argument("--out", required=True)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--voice", default=DEFAULT_VOICE)
    args = parser.parse_args()
    if not args.text and not args.audio_in:
        raise SystemExit("one of --text or --audio-in is required")
    pcm16k = audio_in_to_pcm16k(args.audio_in) if args.audio_in else None

    models = [args.model] + [m for m in FALLBACK_MODELS if m != args.model]
    errors = []
    for i, model in enumerate(models):
        try:
            pcm, transcript = run_turn(model, args.voice,
                                       text=args.text, pcm16k=pcm16k)
            used = model
            break
        except Exception as exc:
            errors.append(str(exc))
            # Fall back one version only on quota exhaustion or a
            # setup-stage failure of the newest model.
            msg = str(exc)
            quota = ("429" in msg or "RESOURCE_EXHAUSTED" in msg
                     or "quota" in msg.lower())
            setup_fail = getattr(exc, "stage", "") in ("setup", "connect")
            if (not (quota or setup_fail)) or i == len(models) - 1:
                raise SystemExit(" | ".join(errors))
    wav = pcm_to_wav(pcm, 24000)
    out = os.path.expanduser(args.out)
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    if out.lower().endswith((".ogg", ".opus")):
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp.write(wav)
            tmp_path = tmp.name
        try:
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", tmp_path,
                            "-c:a", "libopus", "-b:a", "48k", out],
                           check=True)
        finally:
            os.unlink(tmp_path)
    else:
        with open(out, "wb") as fh:
            fh.write(wav)
    print(json.dumps({"ok": True, "model": used, "voice": args.voice,
                      "out": out, "bytes": os.path.getsize(out),
                      "transcript": transcript}, ensure_ascii=False))


if __name__ == "__main__":
    main()
