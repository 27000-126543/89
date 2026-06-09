from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.orm import Session
from typing import List, Optional
from datetime import datetime, date
from app.database import get_db
from app.auth import get_current_active_user, RoleChecker
from app.models import (
    User, UserRole, Department, CleaningTask, TaskStatus, Priority,
    LinenOrder, LinenInventory, LinensType, WashingBatch, LaundryCenter
)
from app.schemas import (
    CleaningTaskCreate, CleaningTaskUpdate, CleaningTaskResponse,
    LinenOrderCreate, LinenOrderUpdate, LinenOrderItem,
    LinenInventoryBase, LinenInventoryUpdate, PaginationParams, TaskStatsResponse
)
from app.services.scheduler import IntelligentScheduler
from app.services.websocket import WebSocketManager

router = APIRouter(prefix="/api/cleaning", tags=["cleaning"])
ws_manager = WebSocketManager()


@router.get("/", response_model=List[CleaningTaskResponse])
def list_cleaning_tasks(
    status: Optional[TaskStatus] = Query(None),
    priority: Optional[Priority] = Query(None),
    department_id: Optional[int] = Query(None),
    assigned_to: Optional[int] = Query(None),
    task_date: Optional[date] = Query(None),
    is_temporary: Optional[bool] = Query(None),
    pagination: PaginationParams = Depends(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    query = db.query(CleaningTask)
    
    if status:
        query = query.filter(CleaningTask.status == status)
    if priority:
        query = query.filter(CleaningTask.priority == priority)
    if department_id:
        query = query.filter(CleaningTask.department_id == department_id)
    if assigned_to:
        query = query.filter(CleaningTask.assigned_to == assigned_to)
    if task_date:
        query = query.filter(CleaningTask.task_date == task_date)
    if is_temporary is not None:
        query = query.filter(CleaningTask.is_temporary == is_temporary)
    
    if pagination.sort_by:
        sort_column = getattr(CleaningTask, pagination.sort_by, None)
        if sort_column:
            if pagination.sort_order == "desc":
                query = query.order_by(sort_column.desc())
            else:
                query = query.order_by(sort_column.asc())
    else:
        query = query.order_by(CleaningTask.created_at.desc())
    
    offset = (pagination.page - 1) * pagination.page_size
    tasks = query.offset(offset).limit(pagination.page_size).all()
    return tasks


@router.get("/stats", response_model=TaskStatsResponse)
def get_cleaning_stats(
    department_id: Optional[int] = Query(None),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    query = db.query(CleaningTask)
    
    if department_id:
        query = query.filter(CleaningTask.department_id == department_id)
    if start_date:
        query = query.filter(CleaningTask.task_date >= start_date)
    if end_date:
        query = query.filter(CleaningTask.task_date <= end_date)
    
    total = query.count()
    pending = query.filter(CleaningTask.status == TaskStatus.PENDING).count()
    in_progress = query.filter(CleaningTask.status == TaskStatus.IN_PROGRESS).count()
    completed = query.filter(CleaningTask.status == TaskStatus.COMPLETED).count()
    overdue = query.filter(CleaningTask.status == TaskStatus.OVERDUE).count()
    cancelled = query.filter(CleaningTask.status == TaskStatus.CANCELLED).count()
    
    return TaskStatsResponse(
        total=total,
        pending=pending,
        in_progress=in_progress,
        completed=completed,
        overdue=overdue,
        cancelled=cancelled
    )


@router.get("/{task_id}", response_model=CleaningTaskResponse)
def get_task_detail(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    task = db.query(CleaningTask).filter(CleaningTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Cleaning task not found"
        )
    return task


@router.post("/", response_model=CleaningTaskResponse, status_code=status.HTTP_201_CREATED)
def create_temporary_cleaning_task(
    task_data: CleaningTaskCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([
        UserRole.ADMIN, UserRole.DEPARTMENT_HEAD, UserRole.LOGISTICS_SUPERVISOR
    ]))
):
    task = CleaningTask(
        task_date=task_data.task_date,
        time_slot=task_data.time_slot,
        cleaning_type=task_data.cleaning_type,
        priority=task_data.priority,
        department_id=task_data.department_id,
        area_to_clean=task_data.area_to_clean,
        is_temporary=True,
        notes=task_data.notes
    )
    
    if task_data.priority == Priority.URGENT:
        task.status = TaskStatus.PENDING
    
    db.add(task)
    db.flush()
    
    scheduler = IntelligentScheduler(db)
    scheduler.auto_assign_cleaning_task(task)
    
    db.commit()
    db.refresh(task)
    
    import asyncio
    asyncio.create_task(ws_manager.broadcast_task_update(
        task_type="cleaning",
        task_id=task.id,
        status=task.status.value,
        message=f"New cleaning task created: {task.cleaning_type}",
        data={"task_id": task.id, "priority": task.priority.value}
    ))
    
    return task


@router.post("/generate-daily", status_code=status.HTTP_201_CREATED)
def generate_daily_tasks(
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([
        UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR
    ]))
):
    scheduler = IntelligentScheduler(db)
    new_tasks = scheduler.generate_daily_cleaning_tasks()
    
    import asyncio
    for task in new_tasks:
        asyncio.create_task(ws_manager.broadcast_task_update(
            task_type="cleaning",
            task_id=task.id,
            status=task.status.value,
            message=f"Daily cleaning task generated for {task.task_date}",
            data={"task_id": task.id, "department_id": task.department_id}
        ))
    
    return {
        "message": f"Generated {len(new_tasks)} daily cleaning tasks",
        "tasks": [{"id": t.id, "department_id": t.department_id} for t in new_tasks]
    }


@router.put("/{task_id}", response_model=CleaningTaskResponse)
def update_task(
    task_id: int,
    task_data: CleaningTaskUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    task = db.query(CleaningTask).filter(CleaningTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Cleaning task not found"
        )
    
    old_status = task.status.value
    
    if task_data.status is not None:
        task.status = task_data.status
    if task_data.assigned_to is not None:
        task.assigned_to = task_data.assigned_to
    if task_data.work_hours is not None:
        task.work_hours = task_data.work_hours
    if task_data.quality_score is not None:
        task.quality_score = task_data.quality_score
    if task_data.notes is not None:
        task.notes = task_data.notes
    
    db.commit()
    db.refresh(task)
    
    import asyncio
    asyncio.create_task(ws_manager.broadcast_task_update(
        task_type="cleaning",
        task_id=task.id,
        status=task.status.value,
        message=f"Cleaning task #{task.id} updated",
        data={"old_status": old_status, "new_status": task.status.value}
    ))
    
    return task


@router.post("/{task_id}/accept", response_model=CleaningTaskResponse)
def accept_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.CLEANER]))
):
    task = db.query(CleaningTask).filter(CleaningTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Cleaning task not found"
        )
    
    if task.status not in [TaskStatus.ASSIGNED, TaskStatus.PENDING]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot accept task with status {task.status.value}"
        )
    
    if task.assigned_to and task.assigned_to != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This task is assigned to another cleaner"
        )
    
    old_status = task.status.value
    task.status = TaskStatus.ACCEPTED
    task.accepted_at = datetime.utcnow()
    task.assigned_to = current_user.id
    
    db.commit()
    db.refresh(task)
    
    import asyncio
    asyncio.create_task(ws_manager.broadcast_task_update(
        task_type="cleaning",
        task_id=task.id,
        status=task.status.value,
        message=f"Task #{task.id} accepted by {current_user.full_name}",
        data={"old_status": old_status, "accepted_by": current_user.id}
    ))
    
    return task


@router.post("/{task_id}/start", response_model=CleaningTaskResponse)
def start_cleaning(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.CLEANER]))
):
    task = db.query(CleaningTask).filter(CleaningTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Cleaning task not found"
        )
    
    if task.status != TaskStatus.ACCEPTED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot start task with status {task.status.value}. Must be ACCEPTED first."
        )
    
    if task.assigned_to != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This task is not assigned to you"
        )
    
    old_status = task.status.value
    task.status = TaskStatus.IN_PROGRESS
    task.started_at = datetime.utcnow()
    
    db.commit()
    db.refresh(task)
    
    import asyncio
    asyncio.create_task(ws_manager.broadcast_task_update(
        task_type="cleaning",
        task_id=task.id,
        status=task.status.value,
        message=f"Cleaning started for task #{task.id}",
        data={"old_status": old_status, "started_at": task.started_at.isoformat()}
    ))
    
    return task


@router.post("/{task_id}/complete", response_model=CleaningTaskResponse)
def complete_task(
    task_id: int,
    quality_score: int = Query(..., ge=0, le=100),
    work_hours: Optional[float] = Query(None, gt=0),
    notes: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.CLEANER]))
):
    task = db.query(CleaningTask).filter(CleaningTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Cleaning task not found"
        )
    
    if task.status != TaskStatus.IN_PROGRESS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot complete task with status {task.status.value}. Must be IN_PROGRESS first."
        )
    
    if task.assigned_to != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This task is not assigned to you"
        )
    
    old_status = task.status.value
    task.status = TaskStatus.COMPLETED
    task.completed_at = datetime.utcnow()
    task.quality_score = quality_score
    
    if work_hours:
        task.work_hours = work_hours
    if notes:
        task.notes = notes
    
    db.commit()
    db.refresh(task)
    
    import asyncio
    asyncio.create_task(ws_manager.broadcast_task_update(
        task_type="cleaning",
        task_id=task.id,
        status=task.status.value,
        message=f"Task #{task.id} completed with quality score {quality_score}",
        data={
            "old_status": old_status,
            "quality_score": quality_score,
            "completed_at": task.completed_at.isoformat()
        }
    ))
    
    return task


@router.get("/my-tasks", response_model=List[CleaningTaskResponse])
def get_my_tasks(
    status: Optional[TaskStatus] = Query(None),
    pagination: PaginationParams = Depends(),
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.CLEANER]))
):
    query = db.query(CleaningTask).filter(CleaningTask.assigned_to == current_user.id)
    
    if status:
        query = query.filter(CleaningTask.status == status)
    
    if pagination.sort_by:
        sort_column = getattr(CleaningTask, pagination.sort_by, None)
        if sort_column:
            if pagination.sort_order == "desc":
                query = query.order_by(sort_column.desc())
            else:
                query = query.order_by(sort_column.asc())
    else:
        query = query.order_by(CleaningTask.priority.desc(), CleaningTask.created_at.desc())
    
    offset = (pagination.page - 1) * pagination.page_size
    tasks = query.offset(offset).limit(pagination.page_size).all()
    return tasks
