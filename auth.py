"""Telegram WebApp init_data verification.

Telegram Mini Apps hand the page a client-side ``initDataUnsafe`` object that
is trivial to spoof (it's just JS the browser executed), plus a separate
signed ``initData`` string. Only the signed string proves who the user
actually is. This module verifies that signature so the server can derive a
trustworthy user id instead of taking the client's word for it.

Algorithm: https://core.telegram.org/bots/webapps#validating-data-received-via-the-web-app
"""
import hashlib
import hmac
import json
import time
import base64
import secrets
from urllib.parse import parse_qsl


def validate_init_data(init_data: str, bot_token: str, max_age_seconds: int = 3600):
    """Return the verified numeric Telegram user id, or None if ``init_data``
    is missing, malformed, unsigned, too old, or doesn't match ``bot_token``.

    ``max_age_seconds`` guards against a leaked/replayed init_data string
    being reused after the session that generated it. It defaults to 1 hour
    (3600s), per the Telegram Mini Apps validation contract: a stolen
    initData is only viable within a short auth_date window (<= 1h). A tab
    kept open longer is expected to re-fetch a fresh initData string.
    """
    if not isinstance(init_data, str) or not init_data or not bot_token:
        return None
    try:
        pairs = parse_qsl(init_data, strict_parsing=True, keep_blank_values=True)
    except ValueError:
        return None
    parsed = dict(pairs)
    received_hash = parsed.pop("hash", None)
    if not received_hash or not received_hash.isascii():
        return None

    check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    computed_hash = hmac.new(secret_key, check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(computed_hash, received_hash):
        return None

    auth_date = parsed.get("auth_date")
    if not auth_date:
        return None
    try:
        now = int(time.time())
        if int(auth_date) > now or now - int(auth_date) > max_age_seconds:
            return None
    except ValueError:
        return None

    user_raw = parsed.get("user")
    if not user_raw:
        return None
    try:
        user = json.loads(user_raw)
        return int(user["id"])
    except (ValueError, KeyError, TypeError):
        return None


SESSION_TTL = 1800
SESSION_MAX_AGE = 7 * 86400

def issue_session(uid, bot_token, deadline=None):
    now = int(time.time())
    deadline = deadline if deadline is not None else now + SESSION_MAX_AGE
    if deadline <= now:
        return None
    payload = {'v': 1, 'uid': uid, 'iat': now, 'exp': min(now + SESSION_TTL, deadline),
               'deadline': deadline, 'nonce': secrets.token_urlsafe(16)}
    encoded = base64.urlsafe_b64encode(json.dumps(payload, separators=(',', ':')).encode()).decode().rstrip('=')
    key = hmac.new(bot_token.encode(), b'sea-battle-session-v1', hashlib.sha256).digest()
    signature = hmac.new(key, encoded.encode(), hashlib.sha256).hexdigest()
    return {'token': encoded + '.' + signature, 'exp': payload['exp'], 'deadline': deadline}

def validate_session(token, bot_token, allow_expired=False):
    if not isinstance(token, str):
        return None, 'auth_failed'
    try:
        encoded, signature = token.split('.')
        key = hmac.new(bot_token.encode(), b'sea-battle-session-v1', hashlib.sha256).digest()
        expected = hmac.new(key, encoded.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return None, 'auth_failed'
        payload = json.loads(base64.urlsafe_b64decode(encoded + '=' * (-len(encoded) % 4)))
        if payload.get('v') != 1 or any(type(payload.get(k)) is not int for k in ('uid','iat','exp','deadline')):
            return None, 'auth_failed'
        now = int(time.time())
        if payload['uid'] <= 0 or payload['iat'] > now + 60 or not payload['iat'] <= payload['exp'] <= payload['deadline']:
            return None, 'auth_failed'
        if now >= payload['deadline'] or (now >= payload['exp'] and not allow_expired):
            return None, 'session_expired'
        return payload, None
    except (ValueError, TypeError, KeyError, UnicodeError, json.JSONDecodeError):
        return None, 'auth_failed'
