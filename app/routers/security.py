from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.orm import Session
from sqlalchemy import func
from typing import List, Optional
from datetime import datetime, date
from app.database import get_db
from app.auth import get_current_active_user, RoleChecker
from app.models import (
    User, UserRole, Department, PatrolRoute, PatrolTask,
    SecurityIncident, TaskStatus, Priority, Alert, AlertType, AlertSeverity
)
from app.schemas import (
    PatrolRouteCreate, PatrolTaskUpdate, SecurityIncidentBase,
    PaginationParams, TaskStatsResponse
)
from app.services.scheduler import IntelligentScheduler
from app.services.websocket import WebSocketManager

router = APIRouter(prefix="/api/security", tags=["security"])
ws_manager = WebSocketManager()


@router.get("/routes")
def list_patrol_routes(
    is_active: Optional[bool] = Query(None),
    risk_level: Optional[int] = Query(None, ge=1, le=5),
    schedule_type: Optional[str] = Query(None),
    pagination: PaginationParams = Depends(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    query = db.query(PatrolRoute)

    if is_active is not None:
        query = query.filter(PatrolRoute.is_active == is_active)
    if risk_level:
        query = query.filter(PatrolRoute.risk_level >= risk_level)
    if schedule_type:
        query = query.filter(PatrolRoute.schedule_type == schedule_type)

    query = query.order_by(PatrolRoute.risk_level.desc(), PatrolRoute.created_at.desc())

    total = query.count()
    offset = (pagination.page - 1) * pagination.page_size
    routes = query.offset(offset).limit(pagination.page_size).all()

    return {
        "items": routes,
        "total": total,
        "page": pagination.page,
        "page_size": pagination.page_size,
        "total_pages": (total + pagination.page_size - 1) // pagination.page_size
    }


@router.get("/routes/{route_id}")
def get_patrol_route(
    route_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    route = db.query(PatrolRoute).filter(PatrolRoute.id == route_id).first()
    if not route:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Patrol route not found"
        )
    return {
        "route": route,
        "departments": route.departments,
        "tasks_count": len(route.tasks)
    }


@router.post("/routes", status_code=status.HTTP_201_CREATED)
def create_patrol_route(
    route_data: PatrolRouteCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.ADMIN, UserRole.SECURITY_CAPTAIN]))
):
    checkpoints_list = [cp.model_dump() if hasattr(cp, 'model_dump') else cp for cp in route_data.checkpoints]

    route = PatrolRoute(
        name=route_data.name,
        description=route_data.description,
        checkpoints=checkpoints_list,
        estimated_duration_min=route_data.estimated_duration_min,
        risk_level=route_data.risk_level,
        schedule_type=route_data.schedule_type,
        is_active=True
    )

    if route_data.department_ids:
        departments = db.query(Department).filter(
            Department.id.in_(route_data.department_ids)
        ).all()
        for dept in departments:
            route.departments.append(dept)

    db.add(route)
    db.commit()
    db.refresh(route)

    import asyncio
    asyncio.create_task(ws_manager.broadcast_task_update(
        task_type="security",
        task_id=route.id,
        status="created",
        message=f"New patrol route created: {route.name}",
        data={"route_id": route.id, "risk_level": route.risk_level}
    ))

    return route


@router.post("/routes/generate-auto")
def generate_auto_route(
    department_ids: Optional[List[int]] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.ADMIN, UserRole.SECURITY_CAPTAIN]))
):
    scheduler = IntelligentScheduler(db)

    if department_ids:
        departments = db.query(Department).filter(Department.id.in_(department_ids)).all()
    else:
        departments = db.query(Department).all()

    if not departments:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No departments found for route generation"
        )

    route = scheduler.generate_patrol_route(departments)

    import asyncio
    asyncio.create_task(ws_manager.broadcast_task_update(
        task_type="security",
        task_id=route.id,
        status="created",
        message=f"Auto-generated patrol route: {route.name}",
        data={"route_id": route.id, "risk_level": route.risk_level}
    ))

    return route


@router.put("/routes/{route_id}")
def update_patrol_route(
    route_id: int,
    route_data: PatrolRouteCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.ADMIN, UserRole.SECURITY_CAPTAIN]))
):
    route = db.query(PatrolRoute).filter(PatrolRoute.id == route_id).first()
    if not route:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Patrol route not found"
        )

    route.name = route_data.name
    route.description = route_data.description
    route.checkpoints = [cp.model_dump() if hasattr(cp, 'model_dump') else cp for cp in route_data.checkpoints]
    route.estimated_duration_min = route_data.estimated_duration_min
    route.risk_level = route_data.risk_level
    route.schedule_type = route_data.schedule_type

    if route_data.department_ids is not None:
        route.departments.clear()
        departments = db.query(Department).filter(
            Department.id.in_(route_data.department_ids)
        ).all()
        for dept in departments:
            route.departments.append(dept)

    db.commit()
    db.refresh(route)
    return route


@router.get("/tasks")
def list_patrol_tasks(
    status: Optional[TaskStatus] = Query(None),
    patrol_route_id: Optional[int] = Query(None),
    assigned_to: Optional[int] = Query(None),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    has_incident: Optional[bool] = Query(None),
    pagination: PaginationParams = Depends(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    query = db.query(PatrolTask)

    if status:
        query = query.filter(PatrolTask.status == status)
    if patrol_route_id:
        query = query.filter(PatrolTask.patrol_route_id == patrol_route_id)
    if assigned_to:
        query = query.filter(PatrolTask.assigned_to == assigned_to)
    if start_date:
        query = query.filter(func.date(PatrolTask.scheduled_start) >= start_date)
    if end_date:
        query = query.filter(func.date(PatrolTask.scheduled_start) <= end_date)
    if has_incident is not None:
        query = query.filter(PatrolTask.incident_detected == has_incident)

    query = query.order_by(PatrolTask.scheduled_start.desc())

    total = query.count()
    offset = (pagination.page - 1) * pagination.page_size
    tasks = query.offset(offset).limit(pagination.page_size).all()

    return {
        "items": tasks,
        "total": total,
        "page": pagination.page,
        "page_size": pagination.page_size,
        "total_pages": (total + pagination.page_size - 1) // pagination.page_size
    }


@router.get("/tasks/stats", response_model=TaskStatsResponse)
def get_patrol_stats(
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    query = db.query(PatrolTask)

    if start_date:
        query = query.filter(func.date(PatrolTask.created_at) >= start_date)
    if end_date:
        query = query.filter(func.date(PatrolTask.created_at) <= end_date)

    total = query.count()
    pending = query.filter(PatrolTask.status == TaskStatus.PENDING).count()
    in_progress = query.filter(PatrolTask.status.in_([
        TaskStatus.ASSIGNED, TaskStatus.ACCEPTED, TaskStatus.IN_PROGRESS
    ])).count()
    completed = query.filter(PatrolTask.status == TaskStatus.COMPLETED).count()
    overdue = query.filter(PatrolTask.status == TaskStatus.OVERDUE).count()
    cancelled = query.filter(PatrolTask.status == TaskStatus.CANCELLED).count()

    return TaskStatsResponse(
        total=total,
        pending=pending,
        in_progress=in_progress,
        completed=completed,
        overdue=overdue,
        cancelled=cancelled
    )


@router.get("/tasks/my")
def get_my_patrol_tasks(
    status: Optional[TaskStatus] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.SECURITY_GUARD, UserRole.SECURITY_CAPTAIN]))
):
    query = db.query(PatrolTask).filter(PatrolTask.assigned_to == current_user.id)

    if status:
        query = query.filter(PatrolTask.status == status)

    tasks = query.order_by(PatrolTask.scheduled_start.desc()).all()
    return tasks


@router.get("/tasks/{task_id}")
def get_patrol_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    task = db.query(PatrolTask).filter(PatrolTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Patrol task not found"
        )
    return {
        "task": task,
        "route": task.route,
        "checkpoints_visited": task.checkpoints_visited
    }


@router.post("/tasks/generate-daily")
def generate_daily_patrol_tasks(
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.ADMIN, UserRole.SECURITY_CAPTAIN]))
):
    scheduler = IntelligentScheduler(db)
    tasks = scheduler.generate_daily_patrol_tasks()

    import asyncio
    for task in tasks:
        if task.assigned_to:
            asyncio.create_task(ws_manager.send_user_notification(
                user_id=task.assigned_to,
                notification_type="new_task",
                message=f"New patrol task {task.task_code} assigned",
                data={"task_id": task.id, "task_code": task.task_code}
            ))
        asyncio.create_task(ws_manager.broadcast_task_update(
            task_type="security",
            task_id=task.id,
            status=task.status.value,
            message=f"Patrol task {task.task_code} created",
            data={"task_code": task.task_code, "assigned_to": task.assigned_to}
        ))

    return {
        "message": f"Generated {len(tasks)} patrol tasks",
        "tasks": tasks
    }


@router.put("/tasks/{task_id}")
async def update_patrol_task(
    task_id: int,
    task_data: PatrolTaskUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.SECURITY_GUARD, UserRole.SECURITY_CAPTAIN]))
):
    task = db.query(PatrolTask).filter(PatrolTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Patrol task not found"
        )

    if current_user.role == UserRole.SECURITY_GUARD and task.assigned_to != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This task is not assigned to you"
        )

    old_status = task.status.value if task.status else None

    if task_data.status is not None:
        task.status = task_data.status
    if task_data.current_location is not None:
        task.current_location = task_data.current_location
    if task_data.current_checkpoint_index is not None:
        task.current_checkpoint_index = task_data.current_checkpoint_index
    if task_data.checkpoints_visited is not None:
        task.checkpoints_visited = [cp.model_dump() if hasattr(cp, 'model_dump') else cp for cp in task_data.checkpoints_visited]
    if task_data.incident_detected is not None:
        task.incident_detected = task_data.incident_detected
    if task_data.incident_reports is not None:
        task.incident_reports = [r.model_dump() if hasattr(r, 'model_dump') else r for r in task_data.incident_reports]

    db.commit()
    db.refresh(task)

    scheduler = IntelligentScheduler(db)
    incidents = scheduler.check_patrol_incidents(task)

    if task.status and task.status.value != old_status:
        await ws_manager.broadcast_task_update(
            task_type="security",
            task_id=task.id,
            status=task.status.value,
            message=f"Patrol task {task.task_code} status updated to {task.status.value}",
            data={"old_status": old_status, "new_status": task.status.value}
        )

    if task_data.current_location:
        await ws_manager.broadcast_task_update(
            task_type="security",
            task_id=task.id,
            status="location_update",
            message=f"Patrol {task.task_code} location updated",
            data={"location": task.current_location}
        )

    return {
        "task": task,
        "incidents_created": len(incidents)
    }


@router.post("/tasks/{task_id}/accept")
async def accept_patrol_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.SECURITY_GUARD]))
):
    task = db.query(PatrolTask).filter(PatrolTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Patrol task not found"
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

    task.status = TaskStatus.ACCEPTED
    db.commit()
    db.refresh(task)

    await ws_manager.broadcast_task_update(
        task_type="security",
        task_id=task.id,
        status=task.status.value,
        message=f"Patrol task {task.task_code} accepted by {current_user.full_name}",
        data={"accepted_by": current_user.id}
    )

    return task


@router.post("/tasks/{task_id}/start")
async def start_patrol_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.SECURITY_GUARD]))
):
    task = db.query(PatrolTask).filter(PatrolTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Patrol task not found"
        )

    if task.assigned_to != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This task is not assigned to you"
        )

    if task.status not in [TaskStatus.ASSIGNED, TaskStatus.ACCEPTED]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot start task with status {task.status.value}"
        )

    task.status = TaskStatus.IN_PROGRESS
    task.actual_start = datetime.utcnow()
    db.commit()
    db.refresh(task)

    await ws_manager.broadcast_task_update(
        task_type="security",
        task_id=task.id,
        status=task.status.value,
        message=f"Patrol {task.task_code} started by {current_user.full_name}",
        data={"started_by": current_user.id, "actual_start": task.actual_start.isoformat()}
    )

    return task


@router.post("/tasks/{task_id}/complete")
async def complete_patrol_task(
    task_id: int,
    task_data: PatrolTaskUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.SECURITY_GUARD]))
):
    task = db.query(PatrolTask).filter(PatrolTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Patrol task not found"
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

    if task_data.checkpoints_visited is not None:
        task.checkpoints_visited = [cp.model_dump() if hasattr(cp, 'model_dump') else cp for cp in task_data.checkpoints_visited]
    if task_data.incident_reports is not None:
        task.incident_reports = [r.model_dump() if hasattr(r, 'model_dump') else r for r in task_data.incident_reports]

    task.status = TaskStatus.COMPLETED
    task.completed_at = datetime.utcnow()

    db.commit()
    db.refresh(task)

    scheduler = IntelligentScheduler(db)
    incidents = scheduler.check_patrol_incidents(task)

    await ws_manager.broadcast_task_update(
        task_type="security",
        task_id=task.id,
        status=task.status.value,
        message=f"Patrol {task.task_code} completed by {current_user.full_name}",
        data={
            "completed_by": current_user.id,
            "completed_at": task.completed_at.isoformat(),
            "incidents_count": len(incidents)
        }
    )

    return {
        "task": task,
        "incidents_created": incidents
    }


@router.post("/tasks/{task_id}/report-incident", status_code=status.HTTP_201_CREATED)
async def report_incident(
    task_id: int,
    incident_data: SecurityIncidentBase,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.SECURITY_GUARD, UserRole.SECURITY_CAPTAIN]))
):
    task = db.query(PatrolTask).filter(PatrolTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Patrol task not found"
        )

    incident = SecurityIncident(
        patrol_task_id=task.id,
        incident_type=incident_data.incident_type,
        description=incident_data.description,
        severity=incident_data.severity,
        location=incident_data.location.model_dump() if hasattr(incident_data.location, 'model_dump') else incident_data.location,
        reported_by=current_user.id,
        images=incident_data.images
    )

    db.add(incident)
    task.incident_detected = True

    if not task.incident_reports:
        task.incident_reports = []
    task.incident_reports.append({
        "type": incident_data.incident_type,
        "description": incident_data.description,
        "severity": incident_data.severity.value,
        "is_incident": True
    })

    db.commit()
    db.refresh(incident)

    captains = db.query(User).filter(
        User.role == UserRole.SECURITY_CAPTAIN,
        User.is_active == True
    ).all()

    for captain in captains:
        alert = Alert(
            alert_type=AlertType.SECURITY_INCIDENT,
            severity=incident.severity,
            title=f"Security Incident: {incident.incident_type}",
            message=incident.description,
            related_task_type="security",
            related_task_id=incident.id,
            recipient_id=captain.id
        )
        db.add(alert)

        await ws_manager.send_user_notification(
            user_id=captain.id,
            notification_type="security_alert",
            message=f"Security incident reported: {incident.incident_type}",
            data={
                "incident_id": incident.id,
                "severity": incident.severity.value,
                "task_id": task.id
            }
        )

    db.commit()

    await ws_manager.broadcast_task_update(
        task_type="security",
        task_id=task.id,
        status="incident_reported",
        message=f"Security incident reported in patrol {task.task_code}",
        data={"incident_id": incident.id, "severity": incident.severity.value}
    )

    return incident


@router.get("/incidents")
def list_security_incidents(
    severity: Optional[AlertSeverity] = Query(None),
    resolved: Optional[bool] = Query(None),
    incident_type: Optional[str] = Query(None),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    pagination: PaginationParams = Depends(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    query = db.query(SecurityIncident)

    if severity:
        query = query.filter(SecurityIncident.severity == severity)
    if resolved is not None:
        query = query.filter(SecurityIncident.resolved == resolved)
    if incident_type:
        query = query.filter(SecurityIncident.incident_type == incident_type)
    if start_date:
        query = query.filter(func.date(SecurityIncident.reported_at) >= start_date)
    if end_date:
        query = query.filter(func.date(SecurityIncident.reported_at) <= end_date)

    query = query.order_by(SecurityIncident.reported_at.desc())

    total = query.count()
    offset = (pagination.page - 1) * pagination.page_size
    incidents = query.offset(offset).limit(pagination.page_size).all()

    return {
        "items": incidents,
        "total": total,
        "page": pagination.page,
        "page_size": pagination.page_size,
        "total_pages": (total + pagination.page_size - 1) // pagination.page_size
    }


@router.get("/incidents/{incident_id}")
def get_incident(
    incident_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    incident = db.query(SecurityIncident).filter(SecurityIncident.id == incident_id).first()
    if not incident:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Security incident not found"
        )
    return incident


@router.post("/incidents/{incident_id}/resolve")
async def resolve_incident(
    incident_id: int,
    resolution_note: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.ADMIN, UserRole.SECURITY_CAPTAIN]))
):
    incident = db.query(SecurityIncident).filter(SecurityIncident.id == incident_id).first()
    if not incident:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Security incident not found"
        )

    incident.resolved = True
    incident.resolved_at = datetime.utcnow()
    incident.resolution_note = resolution_note
    db.commit()
    db.refresh(incident)

    await ws_manager.broadcast_task_update(
        task_type="security",
        task_id=incident.patrol_task_id or 0,
        status="incident_resolved",
        message=f"Security incident #{incident.id} has been resolved",
        data={"incident_id": incident.id, "resolved_by": current_user.id}
    )

    return incident
