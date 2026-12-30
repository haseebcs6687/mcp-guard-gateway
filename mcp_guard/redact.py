"""Hide secrets in tool arguments before they reach the audit log."""

import json
import re
from typing import Any

MASK = "[redacted]"
MAX_STRING = 500
MAX_TOTAL = 4000

_SECRET_NAME = re.compile(
    r"pass(word|wd|phrase|code)|secret|token|api_?key|private_?key|access_?key|"
    r"authorization|credential|cookie|^(pwd|pin|cvv|otp|auth)$"
)
_SECRET_VALUE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"
    r"|(?i:\bbearer\s+)[A-Za-z0-9._~+/=-]{8,}"
    r"|\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*"
    r"|\b(?:sk|pk|rk)[-_][A-Za-z0-9_-]{16,}"
    r"|\bmcpg_[A-Za-z0-9_-]{20,}"
    r"|\bgh[pousr]_[A-Za-z0-9]{20,}"
    r"|\bgithub_pat_[A-Za-z0-9_]{20,}"
    r"|\bgsk_[A-Za-z0-9]{20,}"
    r"|\bxox[a-z]-[A-Za-z0-9-]{10,}"
    r"|\bAIza[A-Za-z0-9_-]{30,}"
    r"|\bA[KS]IA[A-Z0-9]{16}\b"
    r"|(?<=://)[^/\s:@]*:[^/\s@]+(?=@)",
    re.DOTALL,
)


def _normalise(name: str) -> str:
    """apiKey, API-Key and api_key all become api_key."""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])|[-\s.]", "_", name).lower()


def redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            redact(str(key)): MASK if _SECRET_NAME.search(_normalise(str(key))) else redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, str):
        # Mask first: cutting first could leave half a secret that no longer matches.
        masked = _SECRET_VALUE.sub(MASK, value)
        if len(masked) > MAX_STRING:
            return f"{masked[:MAX_STRING]}... ({len(masked)} characters)"
        return masked
    return value


def redacted_json(value: Any) -> str:
    text = json.dumps(redact(value), ensure_ascii=False, default=str)
    if len(text) > MAX_TOTAL:
        return f"{text[:MAX_TOTAL]}... ({len(text)} characters)"
    return text
