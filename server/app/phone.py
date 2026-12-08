"""One exact identity per phone number, matching the tablet's CallerPolicyEngine.canonicalize."""
from __future__ import annotations

_ALLOWED = frozenset("0123456789+ -()")


def normalize_phone(raw: str | None) -> str | None:
    """Return E.164 for the Iranian spellings a carrier or provider may use, otherwise None."""
    value = (raw or "").strip()
    if not value or any(character not in _ALLOWED for character in value):
        return None
    if value.count("+") > 1 or ("+" in value and not value.startswith("+")):
        return None
    digits = "".join(character for character in value if character.isdigit())
    if value.startswith("+") and 8 <= len(digits) <= 15:
        return f"+{digits}"
    if digits.startswith("0098") and len(digits) == 14:
        return f"+{digits[2:]}"
    if digits.startswith("98") and len(digits) == 12:
        return f"+{digits}"
    if digits.startswith("0") and len(digits) == 11:
        return f"+98{digits[1:]}"
    return None
