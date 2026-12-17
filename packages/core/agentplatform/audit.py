"""审计事件：谁在什么时候对什么做了什么，按租户追加写入。"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from .models import AuditLog


def audit(
    db: Session,
    *,
    tenant_id: str | uuid.UUID,
    action: str,
    resource_type: str,
    resource_id: str,
    actor_id: str | uuid.UUID | None = None,
    actor_type: str = "system",
    ip: str | None = None,
    detail: dict[str, Any] | None = None,
) -> AuditLog:
    tid = str(tenant_id)
    row = AuditLog(
        tenant_id=uuid.UUID(tid),
        ts=datetime.now(timezone.utc),
        actor_id=str(actor_id) if actor_id else None,
        actor_type=actor_type,
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id),
        ip=ip,
        detail=dict(detail or {}),
    )
    db.add(row)
    db.flush()
    return row
