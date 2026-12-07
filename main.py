#!/usr/bin/env python3
import os
import json
import logging
import threading
import time
import secrets
import re
import hashlib
import gzip
from functools import lru_cache
from email.utils import formatdate, parsedate_to_datetime
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit
from client_ip import resolve_client_ip
from telegram import BotCommand, MenuButtonWebApp, WebAppInfo
from telegram.ext import Application, CommandHandler, MessageHandler, filters
import config
from bot import start, web_app_data
from api import handle_api
from persist import load as load_state
import sec_headers
import keepalive

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)

PORT = int(os.getenv("PORT", 8080))
STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
MAX_REQUEST_BODY = 3 * 1024 * 1024


class RequestBodyError(ValueError):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code = code
        self.status = status


def _read_exact(stream, length):
    data = stream.read(length)
    if len(data) != length:
        raise RequestBodyError('incomplete_request_body')
    return data


def _read_chunked_body(stream):
    body = bytearray()
    trailer_bytes = 0
    while True:
        line = stream.readline(8193)
        if len(line) > 8192 or not line.endswith(b'\r\n'):
            raise RequestBodyError('invalid_chunked_body')
        size_text = line[:-2].split(b';', 1)[0]
        if not size_text or not re.fullmatch(rb'[0-9A-Fa-f]+', size_text):
            raise RequestBodyError('invalid_chunked_body')
        size = int(size_text, 16)
        if size == 0:
            while True:
                trailer = stream.readline(8193)
                trailer_bytes += len(trailer)
                if (len(trailer) > 8192 or trailer_bytes > 65536 or
                        not trailer.endswith(b'\r\n')):
                    raise RequestBodyError('invalid_chunked_body')
                if trailer == b'\r\n':
                    return bytes(body)
                if b':' not in trailer[:-2]:
                    raise RequestBodyError('invalid_chunked_body')
        if len(body) + size > MAX_REQUEST_BODY:
            raise RequestBodyError('request_too_large', 413)
        body.extend(_read_exact(stream, size))
        if _read_exact(stream, 2) != b'\r\n':
            raise RequestBodyError('invalid_chunked_body')


def _read_request_body(handler):
    """Strictly frame one bounded HTTP request body; reject ambiguous framing."""
    length_values = handler.headers.get_all('Content-Length', [])
    transfer_values = handler.headers.get_all('Transfer-Encoding', [])
    if len(length_values) > 1 or len(transfer_values) > 1:
        raise RequestBodyError('ambiguous_request_framing')
    if length_values:
        raw_length = length_values[0].strip()
        if not re.fullmatch(r'(?:0|[1-9][0-9]*)', raw_length):
            raise RequestBodyError('invalid_content_length')
        length = int(raw_length)
    else:
        length = 0

    if transfer_values:
        coding = transfer_values[0].strip().lower()
        if coding == 'chunked':
            if length_values:
                raise RequestBodyError('ambiguous_request_framing')
            return _read_chunked_body(handler.rfile)
        if coding != 'identity':
            raise RequestBodyError('unsupported_transfer_encoding', 501)
    if length > MAX_REQUEST_BODY:
        raise RequestBodyError('request_too_large', 413)
    return _read_exact(handler.rfile, length) if length else b'{}'

# Changes on every process restart (i.e. every deploy) and stays fixed for as
# long as the process runs -- exactly the cache lifetime we want. index.html
# (always served fresh, see _serve_index) embeds this value in the URLs of
# its own JS/CSS, so a new deploy naturally busts old caches while a given
# deploy's assets can be cached hard by the browser instead of being
# re-downloaded on every single game open.
ASSET_VERSION = secrets.token_hex(8)

# JS/CSS modules whose content changes on every deploy. Requested with a
# ?v=<ASSET_VERSION> query string (see _serve_index), they are safe to cache
# hard -- that exact URL can never point at different content while this
# process is running. Requested without it (a stale cached index.html from
# before this feature existed, or a direct manual hit), they fall back to the
# old no-cache behaviour so nobody gets stuck on outdated game logic.
APP_MODULES = {"style.css", "common.js", "poker_dice.js", "checkers.js", "backgammon.js", "durak.js", "filler.js", "seabattle.js", "i18n.js"}


@lru_cache(maxsize=32)
def _gzip_static(data):
    return gzip.compress(data, compresslevel=6, mtime=0)


def _accepts_gzip(value):
    qualities = {}
    for item in (value or '').split(','):
        fields = [part.strip() for part in item.split(';')]
        coding = fields[0].lower()
        quality = 1.0
        for field in fields[1:]:
            if field.lower().startswith('q='):
                try:
                    quality = float(field[2:])
                except ValueError:
                    quality = 0.0
        qualities[coding] = quality
    return qualities.get('gzip', qualities.get('*', 0.0)) > 0


class MainHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        super().setup()
        # Bound both slow request headers and idle HTTP/1.1 keep-alive waits.
        self.connection.settimeout(15)

    def _cors_origin(self):
        origin = self.headers.get('Origin', '')
        try:
            parsed = urlsplit(origin)
            if (parsed.scheme not in ('http', 'https') or not parsed.netloc or
                    parsed.path or parsed.query or parsed.fragment or parsed.username or parsed.password):
                return None
            allowed = set()
            for configured in (config.WEBAPP_URL, os.getenv('RENDER_EXTERNAL_URL', '')):
                value = urlsplit(configured or '')
                if value.scheme in ('http', 'https') and value.netloc:
                    allowed.add((value.scheme.lower(), value.netloc.lower()))
            host = self.headers.get('Host', '').lower()
            if host:
                allowed.add((parsed.scheme.lower(), host))
            return origin if (parsed.scheme.lower(), parsed.netloc.lower()) in allowed else None
        except ValueError:
            return None

    def _send_cors_headers(self):
        origin = self._cors_origin()
        if origin:
            self.send_header('Access-Control-Allow-Origin', origin)
            self.send_header('Vary', 'Origin')

    def do_OPTIONS(self):
        self.send_response(204)
        sec_headers.send_security_headers(self.send_header)
        self._send_cors_headers()
        self.send_header('Access-Control-Allow-Methods', 'POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.send_header('Access-Control-Max-Age', '600')
        self.send_header('Content-Length', '0')
        self.end_headers()

    def do_GET(self):
        path_only = self.path.split("?", 1)[0]
        if path_only in ("/health", "/app/health"):
            self._json({"status": "ok"})
        elif path_only in ("/", "/index.html", "/static/index.html"):
            self._serve_index()
        elif path_only.startswith("/static/"):
            cache_busted = parse_qs(urlsplit(self.path).query).get('v') == [ASSET_VERSION]
            self._serve_file(path_only[1:], None, cache_busted=cache_busted)
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        try:
            body = _read_request_body(self).decode('utf-8')
        except RequestBodyError as exc:
            self.close_connection = True
            self._json({"error": exc.code}, exc.status)
            return
        except UnicodeDecodeError:
            self.close_connection = True
            self._json({"error": "invalid_utf8"}, 400)
            return
        fwd = self.headers.get("X-Forwarded-For")
        client_ip = resolve_client_ip(
            self.client_address[0], fwd, config.TRUSTED_PROXY_CIDRS
        )
        result = handle_api(self.path, body, client_ip=client_ip)
        self._json(result)


    def do_HEAD(self):
        # UptimeRobot (and most uptime monitors) probe with HEAD, not GET.
        # BaseHTTPRequestHandler returns 501 Not Implemented for any method
        # it doesn't know, so without this the monitor always sees "down"
        # even though GET /health works fine. Mirror do_GET routing but send
        # headers only (no body), as the HTTP spec requires for HEAD.
        path_only = self.path.split("?", 1)[0]
        if path_only in ("/health", "/app/health"):
            code, mime = 200, "application/json; charset=utf-8"
        elif path_only in ("/", "/index.html", "/static/index.html"):
            code, mime = 200, "text/html; charset=utf-8"
        elif path_only.startswith("/static/"):
            file_path = os.path.join(STATIC_DIR, os.path.basename(path_only))
            code = 200 if os.path.isfile(file_path) else 404
            mime = self._guess_mime(file_path) if code == 200 else "application/json; charset=utf-8"
        else:
            code, mime = 404, "application/json; charset=utf-8"
        self.send_response(code)
        sec_headers.send_security_headers(self.send_header)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _serve_index(self):
        # index.html itself must never be cached -- it's what points browsers
        # at the *current* versioned asset URLs below, so a stale copy would
        # keep sending people to a previous deploy's assets forever.
        path = os.path.join(STATIC_DIR, "index.html")
        if not os.path.isfile(path):
            self._json({"error": "not found"}, 404)
            return
        with open(path, "r", encoding="utf-8") as f:
            html = f.read()
        html = html.replace("__ASSET_VERSION__", ASSET_VERSION)
        data = html.encode("utf-8")
        self.send_response(200)
        sec_headers.send_security_headers(self.send_header)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        self.end_headers()
        self.wfile.write(data)

    def _serve_file(self, name, mime, cache_busted=False):
        base_name = os.path.basename(name)
        if base_name.startswith('.'):
            self._json({"error": "not found"}, 404)
            return
        path = os.path.join(STATIC_DIR, base_name)
        if not os.path.isfile(path):
            self._json({"error": "not found"}, 404)
            return
        with open(path, "rb") as f:
            data = f.read()
        stat = os.stat(path)
        last_modified = formatdate(stat.st_mtime, usegmt=True)
        if mime is None:
            mime = self._guess_mime(path)
        compressible = (mime.startswith('text/') or mime in
                        ('application/javascript', 'application/json', 'image/svg+xml'))
        compressed = compressible and len(data) >= 512 and _accepts_gzip(
            self.headers.get('Accept-Encoding', ''))
        body = _gzip_static(data) if compressed else data
        etag = '"' + hashlib.sha256(body).hexdigest() + '"'
        not_modified = False
        if_none_match = self.headers.get("If-None-Match")
        if if_none_match:
            not_modified = any(tag.strip() == "*" or
                               tag.strip().removeprefix("W/") == etag
                               for tag in if_none_match.split(","))
        elif self.headers.get("If-Modified-Since"):
            try:
                since = parsedate_to_datetime(self.headers["If-Modified-Since"])
                not_modified = int(stat.st_mtime) <= int(since.timestamp())
            except (TypeError, ValueError, OverflowError):
                pass
        self.send_response(304 if not_modified else 200)
        sec_headers.send_security_headers(self.send_header)
        self.send_header("ETag", etag)
        self.send_header("Last-Modified", last_modified)
        if compressible:
            self.send_header("Vary", "Accept-Encoding")
        if compressed:
            self.send_header("Content-Encoding", "gzip")
        if not not_modified:
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
        if base_name in APP_MODULES and cache_busted:
            # This exact ?v=<ASSET_VERSION> URL will never point at different
            # content while this process is running, so it's safe to cache
            # hard instead of re-downloading ~150KB of JS/CSS on every single
            # game open, which unconditional no-cache used to cost.
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        elif base_name in APP_MODULES or base_name.endswith('.svg'):
            self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
            self.send_header("Pragma", "no-cache")
            self.send_header("Expires", "0")
        else:
            self.send_header("Cache-Control", "public, max-age=604800, immutable")
        self.end_headers()
        if not not_modified:
            self.wfile.write(body)

    @staticmethod
    def _guess_mime(path):
        ext = os.path.splitext(path)[1].lower()
        return {
            ".svg": "image/svg+xml",
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".gif": "image/gif",
            ".ico": "image/x-icon",
            ".json": "application/json",
        }.get(ext, "application/octet-stream")

    def _json(self, data, code=200):
        text = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(code)
        sec_headers.send_security_headers(self.send_header)
        self._send_cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(text)))
        self.end_headers()
        self.wfile.write(text)

    def log_message(self, fmt, *args):
        # Request-per-poll access entries are useful while debugging, but are
        # too noisy at INFO for the Mini App's regular state polling.
        logger.debug("HTTP %s", args[-1] if args else "")

class AppHTTPServer(ThreadingHTTPServer):
    # Leave headroom for brief bursts of Mini App polling while keeping the
    # kernel accept backlog and active request threads explicitly bounded.
    request_queue_size = 64
    daemon_threads = True
    max_workers = 64

    def __init__(self, *args, **kwargs):
        self._worker_slots = threading.BoundedSemaphore(self.max_workers)
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        if not self._worker_slots.acquire(blocking=False):
            try:
                request.sendall(
                    b"HTTP/1.1 503 Service Unavailable\r\n"
                    b"Connection: close\r\nContent-Length: 0\r\nRetry-After: 1\r\n\r\n")
            except OSError:
                pass
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._worker_slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._worker_slots.release()


def run_http():
    # ThreadingHTTPServer handles each request on its own thread (with
    # daemon_threads=True by default), instead of the old HTTPServer's
    # one-request-at-a-time behaviour where a single slow request (or an AI
    # move computation -- see api.py's UNLOCKED_* paths) froze the entire
    # app -- every game, every player -- for its whole duration.
    server = AppHTTPServer(("0.0.0.0", PORT), MainHandler)
    logger.info("HTTP server on port %s", PORT)
    server.serve_forever()

def run_bot():
    async def setup(app):
        base = config.WEBAPP_URL or os.getenv("RENDER_EXTERNAL_URL", "")
        try:
            me = await app.bot.get_me()
            config.BOT_USERNAME = me.username
            config.BOT_ID = me.id
            logger.info(" Bot username: @%s", me.username)
        except Exception as e:
            logger.warning("Could not get bot info: %s", e)
        cmds = [
            BotCommand("start", " Открыть меню"),
        ]
        try:
            await app.bot.set_my_commands(cmds)
            if base:
                btn = MenuButtonWebApp(text=" Games", web_app=WebAppInfo(url=base))
                await app.bot.set_chat_menu_button(menu_button=btn)
            logger.info(" Menu + commands set")
        except Exception as e:
            logger.warning("Menu setup skipped: %s", e)

    app = Application.builder().token(config.BOT_TOKEN).post_init(setup).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.StatusUpdate.WEB_APP_DATA, web_app_data))
    logger.info("Bot started!")
    app.run_polling()


def _flush_on_sigterm(signum, frame):
    """Persist the latest state before letting SIGTERM stop the process.

    The default SIGTERM action bypasses ``atexit`` and the persistence
    worker's short coalescing window, which can otherwise discard a recent
    move during a restart/deploy.
    """
    import persist
    try:
        persist.flush()
    except Exception:
        logger.exception("Failed to flush state during SIGTERM")
    raise SystemExit(128 + signum)


def run_bot_with_retries(max_attempts=5, sleep=time.sleep):
    """Restart a failed Telegram polling loop with bounded backoff.

    After repeated failure, propagate the exception so the process supervisor
    can restart the service instead of leaving a permanently dead bot behind
    a healthy-looking HTTP process.
    """
    for attempt in range(max_attempts):
        try:
            return run_bot()
        except Exception:
            logger.exception("Telegram bot stopped (attempt %s/%s)", attempt + 1, max_attempts)
            if attempt + 1 >= max_attempts:
                raise
            sleep(min(2 ** attempt, 30))

def main():
    load_state()
    # The notification worker may have started before persisted games were
    # loaded; explicitly wake its durable-outbox scan after restoration.
    import notifications
    notifications.signal_outbox_recovery()
    import api
    api.start_stake_delivery_worker()
    # Persist any in-memory state on exit so the last mutations are not lost
    # (the background persistence worker otherwise flushes on its own cadence).
    import atexit
    import persist
    atexit.register(persist.flush)
    import signal
    signal.signal(signal.SIGTERM, _flush_on_sigterm)

    # HTTP server in background (can run any thread)
    t = threading.Thread(target=run_http, daemon=True)
    t.start()

    # Render Free spins down after 15 min without inbound traffic. Pinging
    # our own /health keeps the instance (and this polling loop) alive.
    keepalive.start()

    # Bot MUST be on main thread (asyncio limitation)
    run_bot_with_retries()

if __name__ == "__main__":
    main()
