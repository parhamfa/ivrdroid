from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from . import caller_lookup_provider as provider
from .auth import require_admin, require_admin_write
from .caller_lookup import (
    discover,
    initialize_caller_lookup_settings,
    lookup_counts,
    lookup_ready,
    read_lines,
    reset_unresolved,
    store_lines,
)
from .database import get_session
from .models import utcnow
from .schemas import CallerLookupCounts, CallerLookupSettingsRequest, CallerLookupSettingsResponse
from .services import audit


router = APIRouter(prefix="/api/admin/v1/caller-lookup", tags=["admin-caller-lookup"])

# Fixed wording only. Nothing the provider sends back is ever shown or stored.
FAILURES = {
    "token_rejected": "Token rejected. Create a new token in the Daftareshoma portal and save it here.",
    "unreachable": "Could not reach Daftareshoma. The server will keep trying.",
    "unexpected": "Daftareshoma answered in a form this server does not understand.",
}


def _response(request: Request, session: Session, row) -> CallerLookupSettingsResponse:
    return CallerLookupSettingsResponse(
        enabled=row.enabled,
        lines=read_lines(request.app.state.cipher, row),
        token_configured=bool(row.token_encrypted),
        counts=CallerLookupCounts(**lookup_counts(session)),
        last_check_at=row.last_check_at,
        last_check_status=row.last_check_status,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
    )


@router.get("", response_model=CallerLookupSettingsResponse)
def get_caller_lookup(
    request: Request,
    _: str = Depends(require_admin),
    session: Session = Depends(get_session),
) -> CallerLookupSettingsResponse:
    row = initialize_caller_lookup_settings(session, request.app.state.settings.development_admin_email)
    session.commit()
    return _response(request, session, row)


@router.put("", response_model=CallerLookupSettingsResponse)
def put_caller_lookup(
    body: CallerLookupSettingsRequest,
    request: Request,
    actor: str = Depends(require_admin_write),
    session: Session = Depends(get_session),
) -> CallerLookupSettingsResponse:
    cipher = request.app.state.cipher
    row = initialize_caller_lookup_settings(session, actor, lock=True)
    if body.enabled and not (body.lines and (body.token or row.token_encrypted)):
        raise HTTPException(status_code=400, detail="Enter the line number and a token before switching caller lookup on")
    if body.token is not None:
        row.token_encrypted = cipher.encrypt(body.token)
    store_lines(cipher, row, body.lines)
    row.enabled = body.enabled
    row.updated_at = utcnow()
    row.updated_by = actor
    # Numbers and the token stay out of the audit trail.
    audit(
        session,
        actor,
        "caller_lookup.settings_updated",
        "caller-lookup",
        {"enabled": body.enabled, "line_count": len(body.lines), "token_changed": body.token is not None},
    )
    if lookup_ready(row):
        # Queue past calls now so the counts are true the moment the page reloads.
        discover(session, cipher, body.lines)
    session.commit()
    return _response(request, session, row)


@router.post("/test", response_model=CallerLookupSettingsResponse)
def test_caller_lookup(
    request: Request,
    actor: str = Depends(require_admin_write),
    session: Session = Depends(get_session),
) -> CallerLookupSettingsResponse:
    row = initialize_caller_lookup_settings(session, actor)
    if not row.token_encrypted:
        raise HTTPException(status_code=400, detail="Save a token before testing the connection")
    token = request.app.state.cipher.decrypt(row.token_encrypted)
    # End the transaction first so no database lock is held while the provider is on the wire.
    session.commit()
    now = utcnow()
    try:
        provider.check_connection(
            request.app.state.settings.caller_lookup_base_url,
            token,
            now.astimezone(provider.PROVIDER_CLOCK).date(),
        )
    except provider.ProviderError as error:
        row.last_check_at = now
        row.last_check_status = error.code
        session.commit()
        # Not 502: Cloudflare replaces 5xx bodies with its own page, which would hide the reason.
        raise HTTPException(status_code=400, detail=FAILURES[error.code]) from None
    row.last_check_at = now
    row.last_check_status = "ok"
    audit(session, actor, "caller_lookup.test_passed", "caller-lookup")
    session.commit()
    return _response(request, session, row)


@router.post("/retry", response_model=CallerLookupSettingsResponse)
def retry_caller_lookup(
    request: Request,
    actor: str = Depends(require_admin_write),
    session: Session = Depends(get_session),
) -> CallerLookupSettingsResponse:
    row = initialize_caller_lookup_settings(session, actor)
    count = reset_unresolved(session)
    audit(session, actor, "caller_lookup.retry_requested", "caller-lookup", {"calls": count})
    session.commit()
    return _response(request, session, row)
