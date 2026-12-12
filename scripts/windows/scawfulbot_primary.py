"""MM loopback upstream for NEXUS. Serve only the approved RTC weights, independently of Relay."""

from __future__ import annotations

import hashlib
import http.client
import json
import logging
import logging.handlers
import secrets
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MODEL = "qwen35-rtc-patch-4k"
WEIGHTS = Path("D:/models/gguf/lmstudio/scawfulbot") / MODEL / (MODEL + "-q8_0.gguf")
DIGEST = "a92f2f5d9c360dd20102adcc7e2841aa7e1d76f13ead514bbdd76c3450f8919c"
EXE = Path("D:/Tools/llama.cpp-qwen4-b12973/llama-server.exe")
HOST, PORT, WORKER = "127.0.0.1", 1234, 18769
CONTEXT = 12288
IDLE_SECONDS = 120
MAX_BODY = 256 * 1024
LOCK = threading.Lock()
LOG = logging.getLogger("scawfulbot")


def version():
    s = WEIGHTS.stat()
    return (s.st_ino, s.st_size, s.st_mtime_ns)


def verify():
    before = version()
    with WEIGHTS.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    if digest != DIGEST or before != version():
        raise ValueError("RTC identity mismatch")
    return before


def ready():
    return EXE.is_file() and WEIGHTS.is_file() and version() == engine.verified


def gpu_available(cold):
    info = subprocess.check_output(
        [
            "nvidia-smi",
            "--query-gpu=power.limit,temperature.gpu,memory.free",
            "--format=csv,noheader,nounits",
        ],
        text=True,
        timeout=5,
    )
    cap, temp, free = map(float, info.splitlines()[0].split(","))
    return 0 < cap <= 400 and temp < 80 and (not cold or free >= 11264)


class Engine:
    def __init__(self, verified):
        self.verified = verified
        self.proc = None
        self.last = 0.0
        self.key = None

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def stop(self):
        if self.running():
            self.proc.terminate()
            self.proc.wait(timeout=10)
            LOG.info("released owned worker")
        self.proc = None
        self.last = 0.0
        self.key = None

    def call(self, path, timeout, body=None):
        conn = http.client.HTTPConnection(HOST, WORKER, timeout=timeout)
        try:
            conn.request(
                "GET" if body is None else "POST",
                path,
                json.dumps(body) if body is not None else None,
                {
                    "Authorization": "Bearer " + self.key,
                    "Content-Type": "application/json",
                },
            )
            resp = conn.getresponse()
            if resp.status != 200:
                raise OSError(f"worker HTTP {resp.status}")
            return json.loads(resp.read(2 * 1024 * 1024))
        finally:
            conn.close()

    def start(self):
        if self.running():
            return
        self.last = 0.0
        self.key = secrets.token_urlsafe(32)
        with tempfile.TemporaryDirectory() as folder:
            keyfile = Path(folder) / "session.key"
            keyfile.write_text(self.key + "\n", encoding="ascii")
            args = [
                str(EXE),
                "-m",
                str(WEIGHTS),
                "--alias",
                MODEL,
                "--host",
                HOST,
                "--port",
                str(WORKER),
                "--api-key-file",
                str(keyfile),
                "--no-webui",
                "--no-slots",
                "--jinja",
                "--reasoning",
                "off",
                "--no-cache-prompt",
                "--no-warmup",
                "--parallel",
                "1",
                "-c",
                str(CONTEXT),
                "-ngl",
                "all",
                "--fit",
                "off",
                "--sleep-idle-seconds",
                "180",
            ]
            self.proc = subprocess.Popen(
                args,
                cwd=EXE.parent,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            deadline = time.monotonic() + 38
            while self.running() and time.monotonic() < deadline:
                try:
                    if self.call("/v1/models", 2)["data"][0]["id"] == MODEL:
                        LOG.info("worker ready pid=%d", self.proc.pid)
                        return
                except (OSError, http.client.HTTPException):
                    pass
                time.sleep(0.25)
        raise OSError("worker startup failed")

    def generate(self, payload):
        deadline = time.monotonic() + 79
        self.start()
        result = self.call(
            "/v1/chat/completions", max(1, deadline - time.monotonic()), payload
        )
        message = result["choices"][0]["message"]
        if result["model"] != MODEL or not (message.get("content") or "").strip():
            raise ValueError("invalid model or empty reply")
        self.last = time.monotonic()
        return result


def request_payload(data):
    if not isinstance(data, dict) or data.get("model") != MODEL or data.get("stream"):
        raise ValueError("model or stream")
    messages = data.get("messages")
    if (
        not isinstance(messages, list)
        or not messages
        or not all(
            isinstance(m, dict)
            and m.get("role") in ("user", "assistant", "system")
            and isinstance(m.get("content"), str)
            for m in messages
        )
    ):
        raise ValueError("text messages required")
    limit = data.get("max_tokens", 1024)
    if type(limit) is not int or not 1 <= limit <= CONTEXT:
        raise ValueError("invalid limit")
    out = dict(
        model=MODEL,
        messages=[{"role": m["role"], "content": m["content"]} for m in messages],
        max_tokens=limit,
        stream=False,
    )
    for name in ("temperature", "top_p"):
        if name in data:
            out[name] = float(data[name])
    return out


class Upstream(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(12)

    def log_message(self, *_):
        pass

    def reply(self, status, payload):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def allowed(self):
        return (
            self.client_address[0] == HOST
            and "Origin" not in self.headers
            and self.headers.get("Host") in {"127.0.0.1:1234", "127.0.0.1:4124"}
        )

    def do_GET(self):
        if not self.allowed():
            return self.reply(403, {})
        if not ready():
            return self.reply(503, {"error": "model changed"})
        if self.path == "/v1/models":
            return self.reply(
                200,
                {
                    "object": "list",
                    "data": [
                        {"object": "model", "id": MODEL, "owned_by": "scawfulbot"}
                    ],
                },
            )
        if self.path == "/api/v0/models/" + MODEL:
            active = engine.running() and engine.last > 0
            return self.reply(
                200,
                {
                    "id": MODEL,
                    "quantization": "Q8_0",
                    "sha256": DIGEST,
                    "state": "loaded" if active else "not-loaded",
                    "loaded_context_length": CONTEXT if active else None,
                },
            )
        self.reply(404, {})

    def do_POST(self):
        if not self.allowed() or self.headers.get_content_type() != "application/json":
            return self.reply(403, {})
        if self.path != "/v1/chat/completions":
            return self.reply(404, {})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 1 <= size <= MAX_BODY:
                return self.reply(413, {})
            payload = request_payload(json.loads(self.rfile.read(size)))
        except (ValueError, TypeError, OverflowError, RecursionError):
            return self.reply(400, {"error": "invalid request or model"})
        if not LOCK.acquire(timeout=3):
            return self.reply(503, {"error": "busy"})
        try:
            start = time.monotonic()
            if not ready() or not gpu_available(not engine.running()):
                return self.reply(503, {"error": "primary unavailable"})
            result = engine.generate(payload)
            LOG.info(
                "completed model=%s tokens=%s latency_s=%.3f",
                MODEL,
                result.get("usage", {}).get("completion_tokens"),
                time.monotonic() - start,
            )
        except Exception as exc:
            LOG.warning("request failed type=%s", type(exc).__name__)
            engine.stop()
            return self.reply(503, {"error": "primary unavailable"})
        finally:
            LOCK.release()
        self.reply(200, result)


class Primary(ThreadingHTTPServer):
    allow_reuse_address = False

    def service_actions(self):
        if LOCK.acquire(blocking=False):
            try:
                if engine.running() and (
                    time.monotonic() - engine.last >= IDLE_SECONDS or not ready()
                ):
                    engine.stop()
            finally:
                LOCK.release()


if __name__ == "__main__":
    handler = logging.handlers.RotatingFileHandler(
        ROOT / "primary.log", maxBytes=500000, backupCount=2
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    LOG.addHandler(handler)
    LOG.setLevel(logging.INFO)
    engine = Engine(verify())
    with Primary((HOST, PORT), Upstream) as server:
        LOG.info("ready %s %s", MODEL, DIGEST)
        try:
            server.serve_forever()
        finally:
            engine.stop()
