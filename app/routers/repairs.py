from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.orm import Session
from sqlalchemy import and_, func
from typing import List, Optional
from datetime import datetime, date
from app.database import get_db
from app.auth import get_current_active_user, RoleChecker
from app.models import (
    User, UserRole, Department, RepairTask, TaskStatus,
    Priority, RepairType, TaskAuditLog
)
from app.schemas import (
    DepartmentCreate, DepartmentUpdate, DepartmentResponse,
    RepairTaskCreate, RepairTaskUpdate, RepairTaskResponse,
    RepairTaskAssignRequest, PaginationParams, PaginatedResponse, TaskStatsResponse
)
from app.services.scheduler import IntelligentScheduler
from app.services.websocket import WebSocketManager


router = APIRouter(prefix="/api/repairs", tags=["repairs"])
ws_manager = WebSocketManager()


def _create_audit_log(
    db: Session,
    task: RepairTask,
    action: str,
    old_status: str,
    new_status: str,
    performed_by: int,
    notes: Optional[str] = None
):
    log = TaskAuditLog(
        repair_task_id=task.id,
        action=action,
        old_status=old_status,
        new_status=new_status,
        performed_by=performed_by,
        notes=notes
    )
    db.add(log)


async def _broadcast_task_update(task: RepairTask, message: str, data: Optional[dict] = None):
    await ws_manager.broadcast_task_update(
        task_type="repair",
        task_id=task.id,
        status=task.status.value,
        message=message,
        data=data
    )


@router.get("/", response_model=PaginatedResponse)
def list_repair_tasks(
    status: Optional[TaskStatus] = Query(None, description="Filter by task status"),
    priority: Optional[Priority] = Query(None, description="Filter by priority"),
    department_id: Optional[int] = Query(None, description="Filter by department"),
    repair_type: Optional[RepairType] = Query(None, description="Filter by repair type"),
    start_date: Optional[date] = Query(None, description="Filter by creation date (start)"),
    end_date: Optional[date] = Query(None, description="Filter by creation date (end)"),
    assigned_to: Optional[int] = Query(None, description="Filter by assigned worker"),
    submitted_by: Optional[int] = Query(None, description="Filter by submitter"),
    pagination: PaginationParams = Depends(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    query = db.query(RepairTask)
    filters = []
    if status:
        filters.append(RepairTask.status == status)
    if priority:
        filters.append(RepairTask.priority == priority)
    if department_id:
        filters.append(RepairTask.department_id == department_id)
    if repair_type:
        filters.append(RepairTask.repair_type == repair_type)
    if start_date:
        filters.append(func.date(RepairTask.created_at) >= start_date)
    if end_date:
        filters.append(func.date(RepairTask.created_at) <= end_date)
    if assigned_to:
        filters.append(RepairTask.assigned_to == assigned_to)
    if submitted_by:
        filters.append(RepairTask.submitted_by == submitted_by)
    if filters:
        query = query.filter(and_(*filters))
    total = query.count()
    query = query.order_by(RepairTask.created_at.desc())
    if pagination.search:
        query = query.filter(
            RepairTask.title.ilike(f"%{pagination.search}%") |
            RepairTask.description.ilike(f"%{pagination.search}%")
        )
    if pagination.sort_by:
        sort_column = getattr(RepairTask, pagination.sort_by, None)
        if sort_column is not None:
            if pagination.sort_order == "desc":
                query = query.order_by(sort_column.desc())
            else:
                query = query.order_by(sort_column.asc())
    items = query.offset((pagination.page - 1) * pagination.page_size).limit(pagination.page_size).all()
    total_pages = (total + pagination.page_size - 1) // pagination.page_size
    return PaginatedResponse(
        items=items,
        total=total,
        page=pagination.page,
        page_size=pagination.page_size,
        total_pages=total_pages
    )


@router.get("/stats", response_model=TaskStatsResponse)
def get_repair_stats(
    department_id: Optional[int] = Query(None, description="Filter by department"),
    start_date: Optional[date] = Query(None, description="Filter by creation date (start)"),
    end_date: Optional[date] = Query(None, description="Filter by creation date (end)"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    query = db.query(RepairTask)
    filters = []
    if department_id:
        filters.append(RepairTask.department_id == department_id)
    if start_date:
        filters.append(func.date(RepairTask.created_at) >= start_date)
    if end_date:
        filters.append(func.date(RepairTask.created_at) <= end_date)
    if filters:
        query = query.filter(and_(*filters))
    total = query.count()
    pending = query.filter(RepairTask.status == TaskStatus.PENDING).count()
    in_progress = query.filter(RepairTask.status.in_([
        TaskStatus.ASSIGNED, TaskStatus.ACCEPTED, TaskStatus.IN_PROGRESS
    ])).count()
    completed = query.filter(RepairTask.status == TaskStatus.COMPLETED).count()
    overdue = query.filter(RepairTask.status == TaskStatus.OVERDUE).count()
    cancelled = query.filter(RepairTask.status == TaskStatus.CANCELLED).count()
    return TaskStatsResponse(
        total=total,
        pending=pending,
        in_progress=in_progress,
        completed=completed,
        overdue=overdue,
        cancelled=cancelled
    )


@router.get("/{task_id}", response_model=RepairTaskResponse)
def get_repair_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    task = db.query(RepairTask).filter(RepairTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Repair task not found"
        )
    return task


@router.post("/", response_model=RepairTaskResponse, status_code=status.HTTP_201_CREATED)
async def create_repair_task(
    task_in: RepairTaskCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    department = db.query(Department).filter(Department.id == task_in.department_id).first()
    if not department:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Department not found"
        )
    task_data = task_in.model_dump()
    if task_data.get("submitted_by") is None:
        task_data["submitted_by"] = current_user.id
    task = RepairTask(**task_data)
    db.add(task)
    db.flush()
    scheduler = IntelligentScheduler(db)
    assigned_worker = scheduler.auto_assign_repair_task(task)
    db.commit()
    db.refresh(task)
    if assigned_worker:
        await ws_manager.send_user_notification(
            user_id=assigned_worker.id,
            notification_type="new_task",
            message=f"New repair task #{task.id} has been assigned to you",
            data={"task_id": task.id, "title": task.title}
        )
    await _broadcast_task_update(
        task=task,
        message=f"New repair task created: {task.title}",
        data={"assigned_to": task.assigned_to}
    )
    return task


@router.put("/{task_id}", response_model=RepairTaskResponse)
async def update_repair_task(
    task_id: int,
    task_in: RepairTaskUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    task = db.query(RepairTask).filter(RepairTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Repair task not found"
        )
    if current_user.role not in [UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR]:
        if task.assigned_to != current_user.id and task.submitted_by != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You don't have permission to update this task"
            )
    old_status = task.status.value
    update_data = task_in.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(task, key, value)
    if "status" in update_data and update_data["status"].value != old_status:
        _create_audit_log(
            db=db,
            task=task,
            action="status_update",
            old_status=old_status,
            new_status=update_data["status"].value,
            performed_by=current_user.id,
            notes=f"Status updated by {current_user.full_name}"
        )
        db.flush()
        await _broadcast_task_update(
            task=task,
            message=f"Task #{task.id} status updated to {update_data['status'].value}",
            data={"updated_by": current_user.id}
        )
    db.commit()
    db.refresh(task)
    return task


@router.post("/{task_id}/assign", response_model=RepairTaskResponse)
async def assign_repair_task(
    task_id: int,
    assign_in: RepairTaskAssignRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR]))
):
    task = db.query(RepairTask).filter(RepairTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Repair task not found"
        )
    worker = db.query(User).filter(
        User.id == assign_in.worker_id,
        User.role == UserRole.MAINTENANCE_WORKER,
        User.is_active == True
    ).first()
    if not worker:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Maintenance worker not found"
        )
    old_status = task.status.value
    old_assignee = task.assigned_to
    task.assigned_to = worker.id
    task.status = TaskStatus.ASSIGNED
    if assign_in.estimated_completion:
        task.estimated_completion = assign_in.estimated_completion
    _create_audit_log(
        db=db,
        task=task,
        action="manual_assign",
        old_status=old_status,
        new_status=TaskStatus.ASSIGNED.value,
        performed_by=current_user.id,
        notes=f"Manually assigned to {worker.full_name} by {current_user.full_name}"
    )
    db.commit()
    db.refresh(task)
    if old_assignee and old_assignee != worker.id:
        await ws_manager.send_user_notification(
            user_id=old_assignee,
            notification_type="task_reassigned",
            message=f"Repair task #{task.id} has been reassigned",
            data={"task_id": task.id}
        )
    await ws_manager.send_user_notification(
        user_id=worker.id,
        notification_type="new_task",
        message=f"Repair task #{task.id} has been assigned to you",
        data={"task_id": task.id, "title": task.title}
    )
    await _broadcast_task_update(
        task=task,
        message=f"Task #{task.id} assigned to {worker.full_name}",
        data={"assigned_to": worker.id, "assigned_by": current_user.id}
    )
    return task


@router.post("/{task_id}/accept", response_model=RepairTaskResponse)
async def accept_repair_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.MAINTENANCE_WORKER]))
):
    task = db.query(RepairTask).filter(RepairTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Repair task not found"
        )
    if task.assigned_to != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This task is not assigned to you"
        )
    if task.status != TaskStatus.ASSIGNED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot accept task with status {task.status.value}"
        )
    old_status = task.status.value
    task.status = TaskStatus.ACCEPTED
    task.accepted_at = datetime.utcnow()
    _create_audit_log(
        db=db,
        task=task,
        action="accept",
        old_status=old_status,
        new_status=TaskStatus.ACCEPTED.value,
        performed_by=current_user.id,
        notes=f"Task accepted by {current_user.full_name}"
    )
    db.commit()
    db.refresh(task)
    await _broadcast_task_update(
        task=task,
        message=f"Task #{task.id} accepted by {current_user.full_name}",
        data={"accepted_by": current_user.id, "accepted_at": task.accepted_at.isoformat()}
    )
    return task


@router.post("/{task_id}/start", response_model=RepairTaskResponse)
async def start_repair_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.MAINTENANCE_WORKER]))
):
    task = db.query(RepairTask).filter(RepairTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Repair task not found"
        )
    if task.assigned_to != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This task is not assigned to you"
        )
    if task.status not in [TaskStatus.ACCEPTED, TaskStatus.ASSIGNED]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot start task with status {task.status.value}"
        )
    old_status = task.status.value
    task.status = TaskStatus.IN_PROGRESS
    task.started_at = datetime.utcnow()
    _create_audit_log(
        db=db,
        task=task,
        action="start",
        old_status=old_status,
        new_status=TaskStatus.IN_PROGRESS.value,
        performed_by=current_user.id,
        notes=f"Work started by {current_user.full_name}"
    )
    db.commit()
    db.refresh(task)
    await _broadcast_task_update(
        task=task,
        message=f"Work started on task #{task.id} by {current_user.full_name}",
        data={"started_by": current_user.id, "started_at": task.started_at.isoformat()}
    )
    return task


@router.post("/{task_id}/complete", response_model=RepairTaskResponse)
async def complete_repair_task(
    task_id: int,
    task_in: RepairTaskUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.MAINTENANCE_WORKER]))
):
    task = db.query(RepairTask).filter(RepairTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Repair task not found"
        )
    if task.assigned_to != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This task is not assigned to you"
        )
    if task.status != TaskStatus.IN_PROGRESS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot complete task with status {task.status.value}"
        )
    if not task_in.resolution:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Resolution is required to complete the task"
        )
    old_status = task.status.value
    task.status = TaskStatus.COMPLETED
    task.completed_at = datetime.utcnow()
    task.resolution = task_in.resolution
    if task_in.parts_used is not None:
        task.parts_used = task_in.parts_used
    if task_in.labor_hours is not None:
        task.labor_hours = task_in.labor_hours
    if task.started_at:
        time_spent = (task.completed_at.replace(tzinfo=None) - task.started_at.replace(tzinfo=None)).total_seconds() / 3600
        if task.labor_hours is None:
            task.labor_hours = round(time_spent, 2)
    _create_audit_log(
        db=db,
        task=task,
        action="complete",
        old_status=old_status,
        new_status=TaskStatus.COMPLETED.value,
        performed_by=current_user.id,
        notes=f"Task completed by {current_user.full_name}. Labor hours: {task.labor_hours}"
    )
    db.commit()
    db.refresh(task)
    if task.submitted_by:
        await ws_manager.send_user_notification(
            user_id=task.submitted_by,
            notification_type="task_completed",
            message=f"Repair task #{task.id} has been completed",
            data={"task_id": task.id, "resolution": task.resolution}
        )
    await _broadcast_task_update(
        task=task,
        message=f"Task #{task.id} completed by {current_user.full_name}",
        data={
            "completed_by": current_user.id,
            "completed_at": task.completed_at.isoformat(),
            "labor_hours": task.labor_hours
        }
    )
    return task


@router.post("/{task_id}/feedback", response_model=RepairTaskResponse)
async def submit_task_feedback(
    task_id: int,
    task_in: RepairTaskUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    task = db.query(RepairTask).filter(RepairTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Repair task not found"
        )
    if task.status != TaskStatus.COMPLETED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Can only submit feedback for completed tasks"
        )
    if task.submitted_by != current_user.id and current_user.role not in [UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the submitter can provide feedback"
        )
    if task_in.satisfaction_score is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Satisfaction score is required"
        )
    if task_in.satisfaction_score < 1 or task_in.satisfaction_score > 5:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Satisfaction score must be between 1 and 5"
        )
    task.satisfaction_score = task_in.satisfaction_score
    if task_in.feedback:
        task.feedback = task_in.feedback
    _create_audit_log(
        db=db,
        task=task,
        action="feedback",
        old_status=task.status.value,
        new_status=task.status.value,
        performed_by=current_user.id,
        notes=f"Feedback submitted. Score: {task_in.satisfaction_score}/5"
    )
    db.commit()
    db.refresh(task)
    if task.assigned_to:
        await ws_manager.send_user_notification(
            user_id=task.assigned_to,
            notification_type="feedback_received",
            message=f"Received feedback for task #{task.id}: {task_in.satisfaction_score}/5",
            data={"task_id": task.id, "satisfaction_score": task_in.satisfaction_score}
        )
    await _broadcast_task_update(
        task=task,
        message=f"Feedback received for task #{task.id}: {task_in.satisfaction_score}/5",
        data={"satisfaction_score": task_in.satisfaction_score}
    )
    return task


@router.get("/{task_id}/audit")
def get_task_audit_logs(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    task = db.query(RepairTask).filter(RepairTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Repair task not found"
        )
    logs = db.query(TaskAuditLog).filter(
        TaskAuditLog.repair_task_id == task_id
    ).order_by(TaskAuditLog.created_at.desc()).all()
    return logs


@router.post("/check-escalation")
async def check_escalation(
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR]))
):
    scheduler = IntelligentScheduler(db)
    pending_tasks = db.query(RepairTask).filter(
        RepairTask.status.in_([TaskStatus.PENDING, TaskStatus.ASSIGNED])
    ).all()
    escalated_count = 0
    for task in pending_tasks:
        was_escalated = scheduler.check_repair_escalation(task)
        if was_escalated:
            escalated_count += 1
            await _broadcast_task_update(
                task=task,
                message=f"Task #{task.id} has been escalated to level {task.escalation_level}",
                data={"escalation_level": task.escalation_level}
            )
    return {
        "message": f"Escalation check completed",
        "tasks_checked": len(pending_tasks),
        "tasks_escalated": escalated_count
    }
