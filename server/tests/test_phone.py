from __future__ import annotations

import pytest

from app.phone import normalize_phone


@pytest.mark.parametrize("raw", ["+98 999 999 9999", "0098-999-999-9999", "989999999999", "09999999999"])
def test_iranian_spellings_share_one_identity(raw: str) -> None:
    assert normalize_phone(raw) == "+989999999999"


@pytest.mark.parametrize(
    "raw",
    [None, "", "anonymous", "+989999999999;12", "+98+9999999999", "tel:+989999999999", "9999999", "۰۹۹۹۹۹۹۹۹۹۹"],
)
def test_anything_else_has_no_identity(raw: str | None) -> None:
    assert normalize_phone(raw) is None
