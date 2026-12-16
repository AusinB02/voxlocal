"""Small web remote for a phone on the same Wi-Fi as the PC."""
from __future__ import annotations

import json
import logging
import os
import queue
import secrets
import socket
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

logger = logging.getLogger(__name__)

DISCOVERY_PORT = 8766
DISCOVERY_MAGIC = b"VOICEPASTE2?"

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="theme-color" content="#090b10">
<meta name="referrer" content="no-referrer">
<title>VoxLocal Remote</title>
<style>
:root {
  color-scheme: dark;
  --bg: #090b10;
  --card: #12161f;
  --line: #242c3e;
  --text: #f3f5f9;
  --muted: #8b93a7;
  --accent: #7c5cff;
  --rec: #ff4d6d;
  --green: #3ddc97;
  --amber: #ffb020;
}
* { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
html, body { margin: 0; min-height: 100%; }
html { -webkit-text-size-adjust: 100%; }
body {
  min-height: 100dvh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: calc(18px + env(safe-area-inset-top)) 16px calc(18px + env(safe-area-inset-bottom));
  background:
    radial-gradient(900px 500px at 15% -10%, rgba(124, 92, 255, .20), transparent 65%),
    radial-gradient(700px 420px at 110% 100%, rgba(61, 220, 151, .08), transparent 62%),
    var(--bg);
  color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  touch-action: manipulation;
  user-select: none;
}
main { width: min(560px, 100%); }
header { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.brand { display: flex; align-items: center; gap: 9px; font-size: 16px; font-weight: 750; letter-spacing: .01em; }
.mark {
  width: 28px; height: 28px; border-radius: 9px;
  display: inline-grid; place-items: center;
  background: linear-gradient(145deg, #9d85ff, var(--accent));
  box-shadow: 0 8px 22px rgba(124, 92, 255, .35);
}
.mark svg { width: 15px; height: 15px; }
.pill {
  font-size: 12px; font-weight: 700; letter-spacing: .04em;
  padding: 7px 11px; border-radius: 999px;
  background: rgba(61, 220, 151, .10); color: var(--green);
  border: 1px solid rgba(61, 220, 151, .18);
}
.pill.live { background: rgba(255, 77, 109, .13); color: #ff8ba0; border-color: rgba(255, 77, 109, .25); }
.pill.work { background: rgba(255, 176, 32, .11); color: var(--amber); border-color: rgba(255, 176, 32, .22); }
.pill.bad { background: rgba(255, 77, 109, .12); color: #ff8ba0; border-color: rgba(255, 77, 109, .22); }
.message {
  min-height: 21px; margin: 13px 2px 13px;
  color: var(--muted); font-size: 13px; line-height: 1.45;
}
.buttons { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.action {
  appearance: none; font: inherit; color: var(--text);
  border: 1px solid var(--line); border-radius: 28px;
  height: clamp(250px, 55vh, 440px);
  padding: 18px 10px;
  display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 12px;
  background: linear-gradient(165deg, #1a2030, #12161f 72%);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, .04), 0 18px 45px rgba(0, 0, 0, .28);
  transition: transform .12s ease, background .2s ease, border-color .2s ease, opacity .2s ease;
  touch-action: manipulation;
}
.action:active { transform: scale(.975); }
.action:disabled { opacity: .38; }
.icon {
  width: 64px; height: 64px; border-radius: 22px;
  display: grid; place-items: center;
  background: rgba(255, 255, 255, .07);
  border: 1px solid rgba(255, 255, 255, .08);
}
.icon svg { width: 31px; height: 31px; }
.label { font-size: clamp(21px, 5.8vw, 28px); font-weight: 750; line-height: 1.04; text-align: center; }
.sub { color: var(--muted); font-size: 11.5px; text-align: center; }
#talk {
  border-color: rgba(124, 92, 255, .38);
  background: linear-gradient(165deg, rgba(124, 92, 255, .17), #12161f 70%);
}
#talk.recording {
  border-color: rgba(255, 77, 109, .50);
  background: linear-gradient(165deg, rgba(255, 77, 109, .20), #1b1218 72%);
}
#talk.recording .icon { background: rgba(255, 77, 109, .18); border-color: rgba(255, 77, 109, .25); }
#shot { border-color: rgba(61, 220, 151, .22); }
#shot .icon { background: rgba(61, 220, 151, .11); border-color: rgba(61, 220, 151, .16); }
.foot {
  display: flex; justify-content: space-between; gap: 12px;
  margin: 13px 3px 0; color: var(--muted); font-size: 11.5px;
}
@media (max-width: 360px) {
  .buttons { gap: 9px; }
  .action { border-radius: 23px; padding: 14px 7px; }
  .icon { width: 54px; height: 54px; border-radius: 18px; }
  .icon svg { width: 27px; height: 27px; }
}
@media (max-height: 620px) {
  .action { height: 46vh; min-height: 215px; }
  .message { margin: 9px 2px; }
}
</style>
</head>
<body>
<main>
  <header>
    <div class="brand">
      <span class="mark" aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3M8 21h8"/></svg>
      </span>
      VoxLocal
    </div>
    <div id="status" class="pill">Ready</div>
  </header>
  <div id="message" class="message" aria-live="polite">Talk on the left. Pictures on the right.</div>
  <div class="buttons">
    <button id="talk" class="action" type="button" aria-label="Start or stop talking">
      <span class="icon" aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3M8 21h8"/></svg>
      </span>
      <span class="label">Start<br>talking</span>
      <span class="sub">Tap to record</span>
    </button>
    <button id="shot" class="action" type="button" aria-label="Take a picture" disabled>
      <span class="icon" aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 8h3l2-3h6l2 3h3v11H4z"/><circle cx="12" cy="13" r="3.5"/></svg>
      </span>
      <span class="label">Take<br>picture</span>
      <span class="sub">Only while talking</span>
    </button>
  </div>
  <div class="foot">
    <span id="shots">No pictures yet</span>
    <span>Same Wi-Fi as the PC</span>
  </div>
</main>
<script>
(() => {
  const key = new URLSearchParams(location.search).get("key") || "";
  const talk = document.getElementById("talk");
  const shot = document.getElementById("shot");
  const status = document.getElementById("status");
  const message = document.getElementById("message");
  const shots = document.getElementById("shots");
  const talkLabel = talk.querySelector(".label");
  const talkSub = talk.querySelector(".sub");
  const shotSub = shot.querySelector(".sub");
  let busy = false;
  let mode = "idle";

  if (!/^[A-Za-z0-9_-]{8,80}$/.test(key)) {
    message.textContent = "This link is missing its key. Copy the full link from VoxLocal.";
    talk.disabled = true;
    shot.disabled = true;
    status.textContent = "No key";
    status.className = "pill bad";
    return;
  }

  const call = async (path, method) => {
    let response;
    try {
      response = await fetch(path + "?key=" + encodeURIComponent(key), {
        method: method,
        cache: "no-store",
        headers: { "Accept": "application/json" }
      });
    } catch (_) {
      throw new Error("Cannot reach the PC. Check that both are on the same Wi-Fi.");
    }
    let data = {};
    try { data = await response.json(); } catch (_) {}
    if (response.status === 403) {
      throw new Error("Wrong key. Copy the link from VoxLocal again.");
    }
    if (!response.ok) throw new Error(data.error || "The PC did not answer.");
    return data;
  };

  const setMode = (data) => {
    mode = data.mode || "idle";
    const recording = mode === "recording";
    const working = mode === "working";
    talk.classList.toggle("recording", recording);
    talk.disabled = working;
    talkLabel.innerHTML = recording ? "Stop<br>talking" : "Start<br>talking";
    talkSub.textContent = recording ? "Tap to send" : "Tap to record";
    shotSub.textContent = recording ? "Tap to save" : "Only while talking";
    shot.disabled = !recording;
    status.textContent = recording ? "Listening" : working ? "Working…" : "Ready";
    status.className = "pill" + (recording ? " live" : working ? " work" : "");
    const count = Number(data.shots || 0);
    shots.textContent = count
      ? count + (count === 1 ? " picture ready" : " pictures ready")
      : "No pictures yet";
    if (recording) message.textContent = "Listening. Tap Stop when you finish.";
    else if (working) message.textContent = "Working on your PC…";
    else message.textContent = "Talk on the left. Pictures on the right.";
  };

  const refresh = async () => {
    try {
      setMode(await call("/api/status", "GET"));
    } catch (error) {
      status.textContent = "Offline";
      status.className = "pill bad";
      message.textContent = error.message || "Cannot reach the PC. Check that both are on the same Wi-Fi.";
    }
  };

  talk.addEventListener("click", async () => {
    if (busy) return;
    busy = true;
    try {
      await call("/api/talk", "POST");
      message.textContent = mode === "recording" ? "Sending…" : "Starting…";
      setTimeout(refresh, 220);
    } catch (error) {
      message.textContent = error.message || "Could not reach the PC.";
    } finally {
      busy = false;
    }
  });

  shot.addEventListener("click", async () => {
    if (busy || shot.disabled) return;
    busy = true;
    try {
      await call("/api/shot", "POST");
      message.textContent = "Picture saved.";
      setTimeout(refresh, 180);
    } catch (error) {
      message.textContent = error.message || "Could not take the picture.";
    } finally {
      busy = false;
    }
  });

  refresh();
  setInterval(refresh, 900);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) refresh();
  });
})();
</script>
</body>
</html>
"""


def new_token() -> str:
    """A private key for the phone link."""
    return secrets.token_urlsafe(12)


def lan_ip() -> str:
    """The address a phone on the same Wi-Fi can reach."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        address = sock.getsockname()[0]
        if address and not address.startswith(("127.", "169.254.")):
            return address
    except OSError:
        pass
    finally:
        sock.close()
    try:
        addresses = {
            item[4][0]
            for item in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
        }
        addresses = {
            item
            for item in addresses
            if not item.startswith(("127.", "169.254."))
        }
        if addresses:
            # A normal home network comes first; VPN and VM networks do not.
            return sorted(
                addresses,
                key=lambda item: (
                    not item.startswith("192.168."),
                    not item.startswith("10."),
                    item,
                ),
            )[0]
    except OSError:
        pass
    return "127.0.0.1"


class _Server(ThreadingHTTPServer):
    # On Windows, SO_REUSEADDR lets a second server bind the same port. That
    # would look like success while the first server gets every request.
    allow_reuse_address = False
    daemon_threads = True


class _Handler(BaseHTTPRequestHandler):
    server_version = "VoxLocalRemote"
    protocol_version = "HTTP/1.1"

    @property
    def remote(self) -> "PhoneRemote":
        return self.server.remote  # type: ignore[attr-defined]

    def log_message(self, format, *args) -> None:
        # The URL contains a private key. Never write it to a log.
        return

    def _key_ok(self) -> bool:
        provided = parse_qs(urlparse(self.path).query).get("key", [""])[0]
        return secrets.compare_digest(
            provided.encode("utf-8", "ignore"),
            self.remote.token.encode("ascii"),
        )

    def _send(self, status: int, body: str, content_type: str) -> None:
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _forbidden(self) -> None:
        self._send(403, "Bad key", "text/plain; charset=utf-8")

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if not self._key_ok():
            self._forbidden()
            return
        if path == "/":
            self._send(200, PAGE, "text/html; charset=utf-8")
        elif path == "/api/status":
            self._send(
                200,
                json.dumps(self.remote.state()),
                "application/json; charset=utf-8",
            )
        elif path == "/favicon.ico":
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
        else:
            self._send(404, "Not found", "text/plain; charset=utf-8")

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if not self._key_ok():
            self._forbidden()
            return
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            length = 0
        if path == "/api/phone_audio":
            if length <= 0:
                self._send(
                    400,
                    json.dumps({"ok": False, "error": "No audio."}),
                    "application/json",
                )
                return
            if length > 25 * 1024 * 1024:
                self._send(
                    413,
                    json.dumps({"ok": False, "error": "Audio too large."}),
                    "application/json",
                )
                return
            data = self.rfile.read(length)
            if self.remote.state().get("mode") != "idle":
                self._send(
                    409,
                    json.dumps({"ok": False, "error": "The PC is busy."}),
                    "application/json",
                )
                return
            try:
                with tempfile.NamedTemporaryFile(
                    prefix="voxlocal-phone-", suffix=".wav", delete=False
                ) as handle:
                    handle.write(data)
                    audio_path = handle.name
            except OSError as exc:
                logger.warning("Phone audio save failed: %s", exc)
                self._send(
                    500,
                    json.dumps({"ok": False, "error": "Could not save audio."}),
                    "application/json",
                )
                return
            self.remote.events.put(("phone_audio", audio_path))
            self._send(200, json.dumps({"ok": True}), "application/json")
            return
        # The phone sends no body, but a body must not poison a reused
        # HTTP/1.1 connection.
        if length > 0:
            self.rfile.read(min(length, 65536))
        if path == "/api/talk":
            self.remote.events.put(("phone_talk", None))
            self._send(200, json.dumps({"ok": True}), "application/json")
        elif path == "/api/shot":
            if self.remote.state().get("mode") != "recording":
                self._send(
                    409,
                    json.dumps({"ok": False, "error": "Start talking first."}),
                    "application/json",
                )
                return
            self.remote.events.put(("phone_shot", None))
            self._send(200, json.dumps({"ok": True}), "application/json")
        else:
            self._send(404, "Not found", "text/plain; charset=utf-8")

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._send(405, "Not allowed", "text/plain; charset=utf-8")


class PhoneRemote:
    """Serve the two-button page on a port, with a private key in the URL."""

    def __init__(
        self,
        events: queue.Queue,
        token: str,
        state_callback,
        port: int = 8765,
        host: str = "0.0.0.0",
    ) -> None:
        self.events = events
        self.token = token
        self._state = state_callback
        self.host = host
        self.port = int(port)
        self.error = ""
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._discovery_sock: socket.socket | None = None
        self._discovery_thread: threading.Thread | None = None
        self._discovery_stop = threading.Event()

    @property
    def running(self) -> bool:
        return self._server is not None

    def start(self) -> bool:
        if self._server is not None:
            return True
        start_port = max(1, min(65535, self.port))
        last_error = ""
        for port in range(start_port, min(65535, start_port + 8) + 1):
            try:
                server = _Server((self.host, port), _Handler)
            except OSError as exc:
                last_error = str(exc)
                continue
            server.remote = self  # type: ignore[attr-defined]
            self.port = port
            self._server = server
            self._thread = threading.Thread(
                target=server.serve_forever,
                args=(0.2,),
                daemon=True,
                name="VoxLocal-Phone",
            )
            self._thread.start()
            self._start_discovery()
            self.error = ""
            logger.info("Phone remote at port %s", port)
            return True
        self.error = last_error or "No free port"
        logger.warning("Phone remote did not start: %s", self.error)
        return False

    def stop(self) -> None:
        self._stop_discovery()
        server, self._server = self._server, None
        if server is not None:
            try:
                server.shutdown()
            except Exception:
                pass
            try:
                server.server_close()
            except Exception:
                pass
        thread, self._thread = self._thread, None
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)

    def state(self) -> dict:
        try:
            state = self._state()
            return state if isinstance(state, dict) else {}
        except Exception:
            logger.exception("Phone state failed")
            return {}

    def url(self) -> str:
        return f"http://{lan_ip()}:{self.port}/?key={self.token}"

    def _start_discovery(self) -> None:
        if self._discovery_thread is not None:
            return
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("", DISCOVERY_PORT))
            sock.settimeout(0.5)
        except OSError as exc:
            logger.warning("Phone discovery did not start: %s", exc)
            return
        self._discovery_sock = sock
        self._discovery_stop.clear()
        self._discovery_thread = threading.Thread(
            target=self._discovery_loop,
            daemon=True,
            name="VoxLocal-Discovery",
        )
        self._discovery_thread.start()
        logger.info("Phone discovery on UDP %s", DISCOVERY_PORT)

    def _discovery_loop(self) -> None:
        sock = self._discovery_sock
        if sock is None:
            return
        logger.info("Phone discovery thread started")
        while not self._discovery_stop.is_set():
            try:
                data, address = sock.recvfrom(256)
            except socket.timeout:
                continue
            except ConnectionResetError:
                # Windows reports an ICMP "port unreachable" from a phone
                # that closed its search socket. Keep listening.
                continue
            except OSError as exc:
                if getattr(exc, "winerror", None) == 10054:
                    continue
                logger.warning("Phone discovery stopped: %s", exc)
                break
            logger.info("Phone discovery packet from %s", address[0])
            if data.strip() != DISCOVERY_MAGIC:
                continue
            # Reply with the address of the network card that can reach the
            # phone. The PC may use Ethernet for its default route.
            local_ip = lan_ip()
            probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                probe.connect(address)
                local_ip = probe.getsockname()[0]
            except OSError:
                pass
            finally:
                probe.close()
            reply = json.dumps(
                {"url": f"http://{local_ip}:{self.port}/?key={self.token}"}
            ).encode("utf-8")
            try:
                sock.sendto(reply, address)
                logger.info("Phone discovery reply sent to %s", address[0])
            except OSError as exc:
                logger.warning("Phone discovery reply failed: %s", exc)

    def _stop_discovery(self) -> None:
        self._discovery_stop.set()
        sock, self._discovery_sock = self._discovery_sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        thread, self._discovery_thread = self._discovery_thread, None
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)
