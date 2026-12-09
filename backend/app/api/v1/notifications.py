"""In-app notifications (Story 12)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_verified_user
from app.models.user import Notification, User
from app.schemas.ledger import NotificationItemOut, NotificationList

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("", response_model=NotificationList)
def list_notifications(
    unread_only: bool = Query(default=False, alias="unreadOnly"),
    page: int = Query(default=1, ge=1),
    pageSize: int = Query(default=20, ge=1, le=100),
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> NotificationList:
    base = [Notification.user_id == user.id]
    shown = base + ([Notification.read.is_(False)] if unread_only else [])
    total = db.scalar(select(func.count()).select_from(Notification).where(*shown)) or 0
    unread = db.scalar(select(func.count()).select_from(Notification).where(*base, Notification.read.is_(False))) or 0
    rows = db.scalars(
        select(Notification).where(*shown).order_by(Notification.created_at.desc(), Notification.id.desc())
        .limit(pageSize).offset((page - 1) * pageSize)
    ).all()
    return NotificationList(
        items=[NotificationItemOut(id=str(n.id), title=n.title, body=n.body, createdAt=n.created_at.isoformat(), read=n.read, linkTo=n.link_to) for n in rows],
        total=total, unreadCount=unread, page=page, pageSize=pageSize,
    )


@router.post("/read-all")
def read_all(user: User = Depends(get_verified_user), db: Session = Depends(get_db)) -> dict:
    result = db.execute(update(Notification).where(Notification.user_id == user.id, Notification.read.is_(False)).values(read=True))
    db.commit()
    return {"updated": result.rowcount or 0}
