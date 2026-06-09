from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.orm import Session
from sqlalchemy import func
from typing import List, Optional
from datetime import datetime, date
from app.database import get_db
from app.auth import get_current_active_user, RoleChecker
from app.models import (
    User, UserRole, Alert, AlertType, AlertSeverity, TaskStatus
)
from app.schemas import (
    AlertResponse, AlertMarkReadRequest, PaginationParams
)
from app.services.websocket import WebSocketManager

router = APIRouter(prefix="/api/alerts", tags=["alerts"])
ws_manager = WebSocketManager()


@router.get("")
def list_alerts(
    alert_type: Optional[AlertType] = Query(None),
    severity: Optional[AlertSeverity] = Query(None),
    is_read: Optional[bool] = Query(None),
    department_id: Optional[int] = Query(None),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    pagination: PaginationParams = Depends(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    query = db.query(Alert)

    if current_user.role not in [UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR]:
        query = query.filter(
            (Alert.recipient_id == current_user.id) |
            (Alert.department_id == current_user.department_id)
        )

    if alert_type:
        query = query.filter(Alert.alert_type == alert_type)
    if severity:
        query = query.filter(Alert.severity == severity)
    if is_read is not None:
        query = query.filter(Alert.is_read == is_read)
    if department_id:
        query = query.filter(Alert.department_id == department_id)
    if start_date:
        query = query.filter(func.date(Alert.created_at) >= start_date)
    if end_date:
        query = query.filter(func.date(Alert.created_at) <= end_date)

    query = query.order_by(Alert.severity.desc(), Alert.created_at.desc())

    total = query.count()
    offset = (pagination.page - 1) * pagination.page_size
    alerts = query.offset(offset).limit(pagination.page_size).all()

    return {
        "items": alerts,
        "total": total,
        "page": pagination.page,
        "page_size": pagination.page_size,
        "total_pages": (total + pagination.page_size - 1) // pagination.page_size
    }


@router.get("/my")
def get_my_alerts(
    is_read: Optional[bool] = Query(None),
    severity: Optional[AlertSeverity] = Query(None),
    alert_type: Optional[AlertType] = Query(None),
    unread_first: bool = True,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    query = db.query(Alert).filter(
        (Alert.recipient_id == current_user.id) |
        (Alert.department_id == current_user.department_id)
    )

    if is_read is not None:
        query = query.filter(Alert.is_read == is_read)
    if severity:
        query = query.filter(Alert.severity == severity)
    if alert_type:
        query = query.filter(Alert.alert_type == alert_type)

    if unread_first:
        query = query.order_by(Alert.is_read.asc(), Alert.severity.desc(), Alert.created_at.desc())
    else:
        query = query.order_by(Alert.created_at.desc())

    alerts = query.limit(100).all()

    unread_count = db.query(Alert).filter(
        (Alert.recipient_id == current_user.id) |
        (Alert.department_id == current_user.department_id),
        Alert.is_read == False
    ).count()

    return {
        "alerts": alerts,
        "unread_count": unread_count
    }


@router.get("/stats")
def get_alert_stats(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    query = db.query(Alert)

    if current_user.role not in [UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR]:
        query = query.filter(
            (Alert.recipient_id == current_user.id) |
            (Alert.department_id == current_user.department_id)
        )

    total = query.count()
    unread = query.filter(Alert.is_read == False).count()

    by_severity = {}
    for severity in AlertSeverity:
        count = query.filter(Alert.severity == severity).count()
        by_severity[severity.value] = count

    by_type = {}
    for alert_type in AlertType:
        count = query.filter(Alert.alert_type == alert_type).count()
        by_type[alert_type.value] = count

    today = datetime.utcnow().date()
    today_alerts = query.filter(
        func.date(Alert.created_at) == today
    ).count()

    return {
        "total": total,
        "unread": unread,
        "by_severity": by_severity,
        "by_type": by_type,
        "today_alerts": today_alerts
    }


@router.get("/{alert_id}")
def get_alert(
    alert_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    alert = db.query(Alert).filter(Alert.id == alert_id).first()
    if not alert:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Alert not found"
        )

    if current_user.role not in [UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR]:
        if alert.recipient_id != current_user.id and alert.department_id != current_user.department_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You don't have permission to view this alert"
            )

    return alert


@router.post("/{alert_id}/read")
async def mark_alert_read(
    alert_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    alert = db.query(Alert).filter(Alert.id == alert_id).first()
    if not alert:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Alert not found"
        )

    if current_user.role not in [UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR]:
        if alert.recipient_id != current_user.id and alert.department_id != current_user.department_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You don't have permission to modify this alert"
            )

    if not alert.is_read:
        alert.is_read = True
        alert.read_at = datetime.utcnow()
        db.commit()
        db.refresh(alert)

        await ws_manager.send_user_notification(
            user_id=current_user.id,
            notification_type="alert_read",
            message=f"Alert #{alert.id} marked as read",
            data={"alert_id": alert.id}
        )

    return alert


@router.post("/mark-read-batch")
async def mark_alerts_read_batch(
    request: AlertMarkReadRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    query = db.query(Alert).filter(Alert.id.in_(request.alert_ids))

    if current_user.role not in [UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR]:
        query = query.filter(
            (Alert.recipient_id == current_user.id) |
            (Alert.department_id == current_user.department_id)
        )

    alerts = query.filter(Alert.is_read == False).all()
    updated_count = 0

    for alert in alerts:
        alert.is_read = True
        alert.read_at = datetime.utcnow()
        updated_count += 1

    db.commit()

    return {
        "message": f"Marked {updated_count} alerts as read",
        "updated_count": updated_count
    }


@router.post("/mark-all-read")
async def mark_all_alerts_read(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    query = db.query(Alert).filter(
        (Alert.recipient_id == current_user.id) |
        (Alert.department_id == current_user.department_id),
        Alert.is_read == False
    )

    alerts = query.all()
    updated_count = 0

    for alert in alerts:
        alert.is_read = True
        alert.read_at = datetime.utcnow()
        updated_count += 1

    db.commit()

    return {
        "message": f"Marked {updated_count} alerts as read",
        "updated_count": updated_count
    }


@router.delete("/{alert_id}")
def delete_alert(
    alert_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR]))
):
    alert = db.query(Alert).filter(Alert.id == alert_id).first()
    if not alert:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Alert not found"
        )

    db.delete(alert)
    db.commit()

    return {"message": "Alert deleted successfully"}


@router.post("/create-test")
async def create_test_alert(
    alert_type: AlertType,
    severity: AlertSeverity,
    title: str,
    message: Optional[str] = None,
    recipient_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.ADMIN]))
):
    alert = Alert(
        alert_type=alert_type,
        severity=severity,
        title=title,
        message=message,
        recipient_id=recipient_id,
        department_id=current_user.department_id
    )

    db.add(alert)
    db.commit()
    db.refresh(alert)

    if recipient_id:
        await ws_manager.send_user_notification(
            user_id=recipient_id,
            notification_type="new_alert",
            message=title,
            data={"alert_id": alert.id, "severity": severity.value}
        )

    await ws_manager.broadcast_task_update(
        task_type="alert",
        task_id=alert.id,
        status="new",
        message=title,
        data={"severity": severity.value, "alert_id": alert.id}
    )

    return alert
