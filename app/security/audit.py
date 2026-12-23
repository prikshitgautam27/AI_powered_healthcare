"""
Security audit trail (logins, failures, deletions, exports).

IP addresses are stored as keyed HMACs: we can still spot repeated abuse from
one address, but the raw IP (personal data under the DPDP Act / GDPR) is never
written to the database.
"""
from __future__ import annotations

import hashlib
import hmac
import logging

from flask import current_app, request

log = logging.getLogger("mediquery.audit")


def _ip_fingerprint() -> str:
    ip = (request.remote_addr or "unknown").encode()
    key = current_app.config["SECRET_KEY"].encode()
    return hmac.new(key, ip, hashlib.sha256).hexdigest()[:32]


def audit(event: str, user_id: int | None = None, detail: str = "") -> None:
    from ..extensions import db
    from ..models import AuditEvent

    try:
        db.session.add(AuditEvent(user_id=user_id, event=event, ip_hmac=_ip_fingerprint(), detail=detail[:255]))
        db.session.commit()
    except Exception:  # auditing must never break the user flow
        db.session.rollback()
        log.exception("audit write failed event=%s", event)
    log.info("audit event=%s user_id=%s", event, user_id)
