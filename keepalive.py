"""Keep a Render Free web service awake.

Render spins down a Free instance after 15 minutes without inbound traffic.
A GET to our own public URL counts as inbound traffic, so a background thread
that probes /health every few minutes keeps both the HTTP service and the
Telegram polling loop running. The probe is cheap and never touches game state.

Disable with KEEPALIVE_ENABLED=0 (for paid plans or local development).
"""
import logging
import os
import threading
import urllib.error
import urllib.request

logger = logging.getLogger(__name__)

DEFAULT_INTERVAL = 300  # seconds; well under Render's 15-minute idle timeout
MIN_INTERVAL = 60
MAX_INTERVAL = 3600
TIMEOUT = 10


def enabled():
    """Return False only when the user explicitly opts out."""
    return os.getenv("KEEPALIVE_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off"
    )


def health_url():
    """Build the public /health URL, or '' when no public URL is configured."""
    raw = (
        os.getenv("KEEPALIVE_URL")
        or os.getenv("WEBAPP_URL")
        or os.getenv("RENDER_EXTERNAL_URL")
        or ""
    ).strip().rstrip("/")
    if not raw:
        return ""
    if not raw.startswith(("http://", "https://")):
        raw = "https://" + raw
    return raw + "/health"


def interval_seconds():
    """Clamp KEEPALIVE_INTERVAL to a safe range."""
    try:
        value = int(os.getenv("KEEPALIVE_INTERVAL", str(DEFAULT_INTERVAL)))
    except ValueError:
        value = DEFAULT_INTERVAL
    return max(MIN_INTERVAL, min(value, MAX_INTERVAL))


def ping(url, timeout=TIMEOUT):
    """Send one GET request and report whether it succeeded."""
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "sea-battle-keepalive/1.0",
            "Cache-Control": "no-cache",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", None) or response.getcode()
            response.read(256)
        if status != 200:
            logger.warning("Keep-alive ping %s returned HTTP %s", url, status)
            return False
        return True
    except (urllib.error.URLError, OSError, ValueError) as e:
        logger.warning("Keep-alive ping failed (%s): %s", url, e)
        return False


def keep_alive(stop_event):
    """Ping until stop_event is set; run once immediately, then on a timer."""
    url = health_url()
    if not url:
        logger.warning(
            "Keep-alive off: set KEEPALIVE_URL/WEBAPP_URL/RENDER_EXTERNAL_URL "
            "to keep a Render Free service awake"
        )
        return
    interval = interval_seconds()
    logger.info("Keep-alive started: GET %s every %ss", url, interval)
    failures = 0
    while not stop_event.is_set():
        if ping(url):
            failures = 0
        else:
            failures += 1
            if failures * interval >= 900:
                logger.error(
                    "Keep-alive has failed for ~%s minutes; the service may "
                    "spin down. Check an external monitor.",
                    failures * interval // 60,
                )
        stop_event.wait(interval)


def start():
    """Start the background thread. Returns its stop event, or None."""
    if not enabled():
        logger.info("Keep-alive disabled by KEEPALIVE_ENABLED")
        return None
    stop_event = threading.Event()
    thread = threading.Thread(
        target=keep_alive, args=(stop_event,), name="keepalive", daemon=True
    )
    thread.start()
    return stop_event
