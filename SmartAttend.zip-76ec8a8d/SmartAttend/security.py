"""Short-lived HMAC tokens used by rotating lecture QR codes."""

import base64
import hashlib
import hmac
import json
import time

QR_ROTATION_SECONDS = 3
ROTATION_SECONDS = 10
TOKEN_VERSION = 1


def _signature(lecture_id, slot, secret):
    key = secret.encode("utf-8") if isinstance(secret, str) else secret
    message = f"smartattend:v{TOKEN_VERSION}:{lecture_id}:{slot}".encode("utf-8")
    digest = hmac.new(key, message, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def generate_token(lecture_id, secret, timestamp=None):
    """Return a compact token for the current QR rotation slot."""
    timestamp = time.time() if timestamp is None else timestamp
    slot = int(timestamp // QR_ROTATION_SECONDS)
    payload = {
        "v": TOKEN_VERSION,
        "l": int(lecture_id),
        "s": slot,
        "t": _signature(int(lecture_id), slot, secret),
    }
    return json.dumps(payload, separators=(",", ":"), sort_keys=True)


def _numeric_code(lecture_id, slot, secret):
    key = secret.encode("utf-8") if isinstance(secret, str) else secret
    message = f"smartattend:checkin-code:v1:{int(lecture_id)}:{slot}".encode("utf-8")
    digest = hmac.new(key, message, hashlib.sha256).digest()
    return f"{int.from_bytes(digest[:8], 'big') % 1_000_000:06d}"


def generate_checkin_code(lecture_id, secret, timestamp=None):
    """Return the lecture's six-digit code for the current 10-second slot."""
    timestamp = time.time() if timestamp is None else timestamp
    slot = int(timestamp // ROTATION_SECONDS)
    return _numeric_code(lecture_id, slot, secret)


def validate_checkin_code(code, lecture_id, secret, timestamp=None):
    """Accept only the current six-digit code slot."""
    code = str(code or "").strip()
    if len(code) != 6 or not code.isascii() or not code.isdigit():
        return False
    timestamp = time.time() if timestamp is None else timestamp
    current_slot = int(timestamp // ROTATION_SECONDS)
    return hmac.compare_digest(code, _numeric_code(lecture_id, current_slot, secret))


def validate_token(payload, lecture_id, secret, timestamp=None, grace_slots=0):
    """Validate a QR payload while its rotation slot is current."""
    try:
        data = json.loads(payload) if isinstance(payload, str) else payload
        if not isinstance(data, dict):
            return False
        if (
            isinstance(data.get("v"), bool)
            or data.get("v") != TOKEN_VERSION
            or isinstance(data.get("l"), bool)
            or data.get("l") != int(lecture_id)
        ):
            return False
        slot = data.get("s")
        token = data.get("t")
        if isinstance(slot, bool) or not isinstance(slot, int) or not isinstance(token, str):
            return False

        timestamp = time.time() if timestamp is None else timestamp
        current_slot = int(timestamp // QR_ROTATION_SECONDS)
        if slot < current_slot - max(0, int(grace_slots)) or slot > current_slot:
            return False
        expected = _signature(int(lecture_id), slot, secret)
        return hmac.compare_digest(token, expected)
    except (TypeError, ValueError, json.JSONDecodeError):
        return False
