from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.orm import Session
from typing import List, Optional
from datetime import datetime
from app.database import get_db
from app.auth import get_current_active_user, RoleChecker
from app.models import (
    User, UserRole, Department, MealMenu, MealOrder, DeliveryTask,
    WasteRecord, WasteType, WasteTransportTask, WasteVehicle, DisposalCenter,
    TaskStatus, Priority
)
from app.schemas import (
    MealMenuCreate, MealMenuBase, MealOrderCreate, MealOrderUpdate,
    DeliveryTaskUpdate, WasteRecordCreate, WasteTransportTaskUpdate,
    WasteVehicleBase, PaginationParams, TaskStatsResponse
)
from app.services.scheduler import IntelligentScheduler
from app.services.websocket import WebSocketManager


router = APIRouter(prefix="/api/waste", tags=["waste"])

ws_manager = WebSocketManager()


@router.get("/records", response_model=List[dict])
def list_waste_records(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    waste_type: Optional[WasteType] = Query(None, description="Filter by waste type"),
    department_id: Optional[int] = Query(None, description="Filter by department"),
    needs_pickup: Optional[bool] = Query(None, description="Filter by pickup status"),
    start_date: Optional[datetime] = Query(None, description="Start date"),
    end_date: Optional[datetime] = Query(None, description="End date")
):
    query = db.query(WasteRecord)
    if waste_type:
        query = query.filter(WasteRecord.waste_type == waste_type)
    if department_id:
        query = query.filter(WasteRecord.department_id == department_id)
    if needs_pickup is not None:
        query = query.filter(WasteRecord.needs_pickup == needs_pickup)
    if start_date:
        query = query.filter(WasteRecord.recorded_at >= start_date)
    if end_date:
        query = query.filter(WasteRecord.recorded_at <= end_date)
    records = query.order_by(WasteRecord.recorded_at.desc()).all()
    return records


@router.post("/records", response_model=dict, status_code=status.HTTP_201_CREATED)
async def upload_waste_record(
    record_in: WasteRecordCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.CLEANER, UserRole.WASTE_WORKER, UserRole.ADMIN]))
):
    department = db.query(Department).filter(
        Department.id == record_in.department_id
    ).first()
    if not department:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Department not found"
        )
    
    record = WasteRecord(
        **record_in.model_dump(exclude={"recorded_by"}),
        recorded_by=current_user.id
    )
    
    db.add(record)
    db.commit()
    db.refresh(record)
    
    await ws_manager.broadcast_task_update(
        task_type="waste_record",
        task_id=record.id,
        status="recorded",
        message=f"New waste record uploaded: {record.waste_type.value} - {record.weight_kg}kg",
        data={
            "waste_type": record.waste_type.value,
            "weight_kg": record.weight_kg,
            "department_id": record.department_id,
            "needs_pickup": record.needs_pickup,
            "is_full": record.is_full
        }
    )
    
    return record


@router.get("/transport-tasks", response_model=List[dict])
def list_transport_tasks(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    status: Optional[TaskStatus] = Query(None, description="Filter by status"),
    waste_type: Optional[WasteType] = Query(None, description="Filter by waste type")
):
    query = db.query(WasteTransportTask)
    if status:
        query = query.filter(WasteTransportTask.status == status)
    if waste_type:
        query = query.filter(WasteTransportTask.waste_type == waste_type)
    tasks = query.order_by(WasteTransportTask.created_at.desc()).all()
    return tasks


@router.get("/transport-tasks/stats", response_model=TaskStatsResponse)
def get_transport_stats(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    query = db.query(WasteTransportTask)
    
    total = query.count()
    pending = query.filter(WasteTransportTask.status == TaskStatus.PENDING).count()
    in_progress = query.filter(WasteTransportTask.status.in_([
        TaskStatus.ASSIGNED, TaskStatus.ACCEPTED, TaskStatus.IN_PROGRESS
    ])).count()
    completed = query.filter(WasteTransportTask.status == TaskStatus.COMPLETED).count()
    overdue = query.filter(WasteTransportTask.status == TaskStatus.OVERDUE).count()
    cancelled = query.filter(WasteTransportTask.status == TaskStatus.CANCELLED).count()
    
    return TaskStatsResponse(
        total=total,
        pending=pending,
        in_progress=in_progress,
        completed=completed,
        overdue=overdue,
        cancelled=cancelled
    )


@router.get("/transport-tasks/{task_id}", response_model=dict)
def get_transport_task_detail(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    task = db.query(WasteTransportTask).filter(WasteTransportTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transport task not found"
        )
    return task


@router.post("/generate-tasks", response_model=List[dict])
async def generate_transport_tasks(
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR, UserRole.WASTE_WORKER]))
):
    scheduler = IntelligentScheduler(db)
    tasks = scheduler.check_waste_pickup_needed()
    
    for task in tasks:
        await ws_manager.broadcast_task_update(
            task_type="waste_transport",
            task_id=task.id,
            status=task.status.value,
            message=f"Waste transport task generated: {task.task_code}",
            data={
                "task_code": task.task_code,
                "waste_type": task.waste_type.value,
                "total_weight_kg": task.total_weight_kg,
                "assigned_to": task.assigned_to,
                "vehicle_id": task.vehicle_id
            }
        )
    
    return tasks


@router.put("/transport-tasks/{task_id}", response_model=dict)
async def update_transport_task(
    task_id: int,
    task_in: WasteTransportTaskUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.WASTE_WORKER, UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR]))
):
    task = db.query(WasteTransportTask).filter(WasteTransportTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transport task not found"
        )
    if current_user.role == UserRole.WASTE_WORKER and task.assigned_to != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to update this task"
        )
    
    old_status = task.status.value
    update_data = task_in.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(task, key, value)
    
    db.commit()
    db.refresh(task)
    
    broadcast_data = {}
    if task_in.current_location:
        broadcast_data["current_location"] = task_in.current_location
    if task_in.current_weight is not None:
        broadcast_data["current_weight"] = task_in.current_weight
    if task_in.temperature is not None:
        broadcast_data["temperature"] = task_in.temperature
    if task_in.status:
        broadcast_data["old_status"] = old_status
        broadcast_data["new_status"] = task_in.status.value
    
    if broadcast_data:
        await ws_manager.broadcast_task_update(
            task_type="waste_transport",
            task_id=task.id,
            status=task.status.value,
            message=f"Waste transport task {task.task_code} updated",
            data=broadcast_data
        )
    
    return task


@router.post("/transport-tasks/{task_id}/start", response_model=dict)
async def start_transport(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.WASTE_WORKER, UserRole.ADMIN]))
):
    task = db.query(WasteTransportTask).filter(WasteTransportTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transport task not found"
        )
    if task.assigned_to != current_user.id and current_user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to update this task"
        )
    if task.status not in [TaskStatus.PENDING, TaskStatus.ASSIGNED, TaskStatus.ACCEPTED]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot start task with status: {task.status.value}"
        )
    
    task.status = TaskStatus.IN_PROGRESS
    task.started_at = datetime.utcnow()
    
    db.commit()
    db.refresh(task)
    
    await ws_manager.broadcast_task_update(
        task_type="waste_transport",
        task_id=task.id,
        status=TaskStatus.IN_PROGRESS.value,
        message=f"Waste transport started: {task.task_code}",
        data={"started_at": task.started_at.isoformat()}
    )
    
    return task


@router.post("/transport-tasks/{task_id}/pickup", response_model=dict)
async def mark_pickup_complete(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.WASTE_WORKER, UserRole.ADMIN]))
):
    task = db.query(WasteTransportTask).filter(WasteTransportTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transport task not found"
        )
    if task.assigned_to != current_user.id and current_user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to update this task"
        )
    if task.status != TaskStatus.IN_PROGRESS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot mark pickup for task with status: {task.status.value}"
        )
    
    task.pickup_completed_at = datetime.utcnow()
    
    db.commit()
    db.refresh(task)
    
    await ws_manager.broadcast_task_update(
        task_type="waste_transport",
        task_id=task.id,
        status=task.status.value,
        message=f"Waste pickup completed for task {task.task_code}",
        data={"pickup_completed_at": task.pickup_completed_at.isoformat()}
    )
    
    return task


@router.post("/transport-tasks/{task_id}/deliver", response_model=dict)
async def mark_delivered_to_disposal(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.WASTE_WORKER, UserRole.ADMIN]))
):
    task = db.query(WasteTransportTask).filter(WasteTransportTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transport task not found"
        )
    if task.assigned_to != current_user.id and current_user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to update this task"
        )
    if task.status != TaskStatus.IN_PROGRESS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot mark delivery for task with status: {task.status.value}"
        )
    
    task.delivered_at = datetime.utcnow()
    
    db.commit()
    db.refresh(task)
    
    await ws_manager.broadcast_task_update(
        task_type="waste_transport",
        task_id=task.id,
        status=task.status.value,
        message=f"Waste delivered to disposal center for task {task.task_code}",
        data={"delivered_at": task.delivered_at.isoformat()}
    )
    
    return task


@router.post("/transport-tasks/{task_id}/complete", response_model=dict)
async def complete_transport_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.WASTE_WORKER, UserRole.ADMIN]))
):
    task = db.query(WasteTransportTask).filter(WasteTransportTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transport task not found"
        )
    if task.assigned_to != current_user.id and current_user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to update this task"
        )
    if task.status != TaskStatus.IN_PROGRESS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot complete task with status: {task.status.value}"
        )
    
    task.status = TaskStatus.COMPLETED
    task.completed_at = datetime.utcnow()
    
    if task.vehicle:
        task.vehicle.status = "available"
        task.vehicle.current_load = 0
    
    db.commit()
    db.refresh(task)
    
    await ws_manager.broadcast_task_update(
        task_type="waste_transport",
        task_id=task.id,
        status=TaskStatus.COMPLETED.value,
        message=f"Waste transport task completed: {task.task_code}",
        data={"completed_at": task.completed_at.isoformat()}
    )
    
    return task


@router.get("/vehicles", response_model=List[dict])
def list_vehicles(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    status: Optional[str] = Query(None, description="Filter by status")
):
    query = db.query(WasteVehicle)
    if status:
        query = query.filter(WasteVehicle.status == status)
    vehicles = query.order_by(WasteVehicle.created_at.desc()).all()
    return vehicles


@router.post("/vehicles", response_model=dict, status_code=status.HTTP_201_CREATED)
def register_vehicle(
    vehicle_in: WasteVehicleBase,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR]))
):
    existing = db.query(WasteVehicle).filter(
        WasteVehicle.plate_number == vehicle_in.plate_number
    ).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Vehicle with this plate number already exists"
        )
    
    vehicle = WasteVehicle(**vehicle_in.model_dump())
    db.add(vehicle)
    db.commit()
    db.refresh(vehicle)
    
    return vehicle


@router.put("/vehicles/{vehicle_id}", response_model=dict)
def update_vehicle(
    vehicle_id: int,
    vehicle_in: WasteVehicleBase,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR]))
):
    vehicle = db.query(WasteVehicle).filter(WasteVehicle.id == vehicle_id).first()
    if not vehicle:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Vehicle not found"
        )
    
    existing = db.query(WasteVehicle).filter(
        WasteVehicle.plate_number == vehicle_in.plate_number,
        WasteVehicle.id != vehicle_id
    ).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Vehicle with this plate number already exists"
        )
    
    update_data = vehicle_in.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(vehicle, key, value)
    
    db.commit()
    db.refresh(vehicle)
    
    return vehicle


@router.get("/disposal-centers", response_model=List[dict])
def list_disposal_centers(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    status: Optional[str] = Query(None, description="Filter by status")
):
    query = db.query(DisposalCenter)
    if status:
        query = query.filter(DisposalCenter.status == status)
    centers = query.order_by(DisposalCenter.created_at.desc()).all()
    return centers


@router.post("/disposal-centers", response_model=dict, status_code=status.HTTP_201_CREATED)
def add_disposal_center(
    center_in: dict,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR]))
):
    existing = db.query(DisposalCenter).filter(
        DisposalCenter.name == center_in.get("name")
    ).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Disposal center with this name already exists"
        )
    
    center = DisposalCenter(
        name=center_in.get("name"),
        address=center_in.get("address"),
        accepted_waste_types=center_in.get("accepted_waste_types", []),
        max_capacity=center_in.get("max_capacity", 10000),
        status=center_in.get("status", "operational"),
        operating_hours=center_in.get("operating_hours")
    )
    
    db.add(center)
    db.commit()
    db.refresh(center)
    
    return center


@router.post("/check-pickup", response_model=dict)
async def check_pickup_needed(
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR, UserRole.WASTE_WORKER]))
):
    scheduler = IntelligentScheduler(db)
    tasks = scheduler.check_waste_pickup_needed()
    
    for task in tasks:
        await ws_manager.broadcast_task_update(
            task_type="waste_transport",
            task_id=task.id,
            status=task.status.value,
            message=f"Waste pickup needed - task generated: {task.task_code}",
            data={
                "task_code": task.task_code,
                "waste_type": task.waste_type.value,
                "total_weight_kg": task.total_weight_kg
            }
        )
    
    pending_records = db.query(WasteRecord).filter(
        WasteRecord.needs_pickup == True
    ).count()
    
    return {
        "message": f"Checked waste pickup needs",
        "pending_records": pending_records,
        "tasks_generated": len(tasks),
        "tasks": tasks
    }
