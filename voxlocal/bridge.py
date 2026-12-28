"""Local HTTP bridge for AI agents (127.0.0.1:8767) and the speech API (8768).

Agent bridge:
  GET  /health    -> {"ok": true, "engine_ready": true}
  GET  /state     -> full app state
  POST /work      -> {"label": "Writing code", "app"?: "Freebuff"}
  POST /ready     -> {"app"?: "Freebuff"}  (no app clears all apps)
  POST /speak     -> {"text", "app"?, "voice"?, "speed"?, "volume"?, "final"?}
  POST /stop      -> {}
  POST /settings  -> {"voice"?, "speed"?, "volume"?, "overlay_scale"?, "overlay_show"?, "work_status_show"?}
  POST /clear     -> {}
  POST /show      -> bring the main window back from the tray

Speech API:
  GET  /health            -> {"ok": true, "providers": [...], "voices": [...]}
  POST /synth             -> {"text", "voice"?, "speed"?} -> WAV audio
  POST /v1/audio/speech   -> OpenAI-compatible text to speech -> WAV audio
"""
from __future__ import annotations

import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .tts import DEFAULT_VOICE, OPENAI_VOICES, TTSService

BRIDGE_PORT = 8767
SYNTH_PORT = 8768

logger = logging.getLogger(__name__)


class _Server(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True


class _BaseHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    @property
    def tts(self) -> TTSService:
        return self.server.tts  # type: ignore[attr-defined]

    def log_message(self, format, *args) -> None:  # noqa: A002
        return

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        logger.debug(
            "HTTP %s %s -> %d (%d bytes) from %s",
            getattr(self, "command", "?"),
            getattr(self, "path", "?"),
            status,
            len(body),
            self.client_address[0] if self.client_address else "?",
        )
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_json(self, status: int, payload: dict) -> None:
        self._send(
            status,
            json.dumps(payload).encode("utf-8"),
            "application/json; charset=utf-8",
        )

    def _read_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        raw = self.rfile.read(min(length, 1_000_000)) if length > 0 else b"{}"
        try:
            value = json.loads(raw.decode("utf-8", errors="replace"))
        except Exception:
            return {}
        return value if isinstance(value, dict) else {}


def _number(value) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


class _BridgeHandler(_BaseHandler):
    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == "/health":
            self._send_json(
                200, {"ok": True, "engine_ready": self.tts.is_ready()}
            )
        elif path == "/state":
            self._send_json(200, self.tts.snapshot())
        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        body = self._read_json()
        tts = self.tts

        if path == "/speak":
            text = body.get("text")
            if not isinstance(text, str) or not text.strip():
                self._send_json(400, {"error": "text is empty"})
                return
            voice = body.get("voice") if isinstance(body.get("voice"), str) else None
            source = body.get("source") if isinstance(body.get("source"), str) else "agent"
            app = body.get("app") if isinstance(body.get("app"), str) else ""
            final = body.get("final") is True
            try:
                message_id = tts.speak(
                    text,
                    voice=voice,
                    speed=_number(body.get("speed")),
                    volume=_number(body.get("volume")),
                    source=source,
                    final=final,
                    app=app,
                )
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            self._send_json(200, {"ok": True, "id": message_id})

        elif path == "/work":
            app = body.get("app") if isinstance(body.get("app"), str) else ""
            label = body.get("label") if isinstance(body.get("label"), str) else ""
            tts.set_working(app, True, label)
            self._send_json(200, {"ok": True})

        elif path == "/ready":
            app = body.get("app")
            if isinstance(app, str):
                tts.set_working(app, False, None)
            else:
                tts.clear_working()
            self._send_json(200, {"ok": True})

        elif path == "/status":
            working = body.get("working") is True
            app = body.get("app") if isinstance(body.get("app"), str) else ""
            label = body.get("label") if isinstance(body.get("label"), str) else None
            tts.set_working(app, working, label)
            self._send_json(200, {"ok": True})

        elif path == "/stop":
            tts.stop()
            self._send_json(200, {"ok": True})

        elif path == "/settings":
            settings = tts.update_settings(
                voice=body.get("voice") if isinstance(body.get("voice"), str) else None,
                speed=_number(body.get("speed")),
                volume=_number(body.get("volume")),
                overlay_scale=_number(body.get("overlay_scale")),
                overlay_show=(
                    body.get("overlay_show")
                    if isinstance(body.get("overlay_show"), bool)
                    else None
                ),
                work_status_show=(
                    body.get("work_status_show")
                    if isinstance(body.get("work_status_show"), bool)
                    else None
                ),
            )
            self._send_json(200, {"ok": True, "settings": settings})

        elif path == "/clear":
            tts.clear_history()
            self._send_json(200, {"ok": True})

        elif path == "/show":
            on_show = getattr(self.server, "on_show", None)
            if on_show is not None:
                try:
                    on_show()
                except Exception:
                    logger.exception("Show handler failed")
            self._send_json(200, {"ok": True})

        else:
            self._send_json(404, {"error": "not found"})


class _SynthHandler(_BaseHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path.split("?", 1)[0] == "/health":
            self._send_json(200, self.tts.brief())
        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path not in ("/synth", "/v1/audio/speech", "/audio/speech"):
            self._send_json(404, {"error": "not found"})
            return
        body = self._read_json()
        if path == "/synth":
            text = body.get("text")
            voice = body.get("voice") if isinstance(body.get("voice"), str) else None
        else:
            text = body.get("input")
            raw_voice = body.get("voice")
            raw_voice = raw_voice if isinstance(raw_voice, str) else ""
            voice = OPENAI_VOICES.get(raw_voice, raw_voice or DEFAULT_VOICE)
        speed = _number(body.get("speed"))
        if not isinstance(text, str) or not text.strip():
            self._send_json(400, {"error": "text is empty"})
            return
        try:
            wav = self.tts.synthesize_wav(text, voice or None, speed)
        except ValueError as exc:
            self._send_json(400, {"error": str(exc)})
            return
        except Exception as exc:
            logger.warning("Speech API failed: %s", exc)
            self._send_json(500, {"error": str(exc)})
            return
        self._send(200, wav, "audio/wav")


def start_servers(tts: TTSService, on_show=None) -> list[ThreadingHTTPServer]:
    """Start the agent bridge and the speech API in background threads."""
    servers: list[ThreadingHTTPServer] = []
    for name, handler, port in (
        ("agent bridge", _BridgeHandler, BRIDGE_PORT),
        ("speech API", _SynthHandler, SYNTH_PORT),
    ):
        try:
            server = _Server(("127.0.0.1", port), handler)
        except OSError as exc:
            logger.error("Could not start the %s on port %s: %s", name, port, exc)
            continue
        server.tts = tts  # type: ignore[attr-defined]
        server.on_show = on_show  # type: ignore[attr-defined]
        thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.2},
            daemon=True,
            name=f"VoxLocal-{name.title().replace(' ', '-')}",
        )
        thread.start()
        servers.append(server)
        logger.info("Local %s ready on 127.0.0.1:%s", name, port)
    return servers
