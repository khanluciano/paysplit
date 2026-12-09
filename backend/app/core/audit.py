from __future__ import annotations

import uuid

from app.models.audit_log import AuditLog


def record_audit(
    db,
    action: str,
    actor_user_id: uuid.UUID | None = None,
    *,
    entity_type: str | None = None,
    entity_id: uuid.UUID | str | None = None,
    metadata_json: dict | None = None,
    ip_address: str | None = None,
) -> None:
    db.add(
        AuditLog(
            actor_user_id=actor_user_id,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id) if entity_id is not None else None,
            metadata_json=metadata_json or {},
            ip_address=ip_address,
        )
    )
