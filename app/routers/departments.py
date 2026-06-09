from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.orm import Session
from typing import List, Optional
from datetime import datetime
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


router = APIRouter(prefix="/api/departments", tags=["departments"])


@router.get("/", response_model=List[DepartmentResponse])
def list_departments(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    floor: Optional[int] = Query(None, description="Filter by floor"),
    building: Optional[str] = Query(None, description="Filter by building")
):
    query = db.query(Department)
    if floor is not None:
        query = query.filter(Department.floor == floor)
    if building:
        query = query.filter(Department.building == building)
    departments = query.order_by(Department.code).all()
    return departments


@router.get("/{dept_id}", response_model=DepartmentResponse)
def get_department(
    dept_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    department = db.query(Department).filter(Department.id == dept_id).first()
    if not department:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Department not found"
        )
    return department


@router.post("/", response_model=DepartmentResponse, status_code=status.HTTP_201_CREATED)
def create_department(
    department_in: DepartmentCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.ADMIN]))
):
    existing = db.query(Department).filter(
        (Department.name == department_in.name) |
        (Department.code == department_in.code)
    ).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Department with this name or code already exists"
        )
    department = Department(**department_in.model_dump())
    db.add(department)
    db.commit()
    db.refresh(department)
    return department


@router.put("/{dept_id}", response_model=DepartmentResponse)
def update_department(
    dept_id: int,
    department_in: DepartmentUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.ADMIN]))
):
    department = db.query(Department).filter(Department.id == dept_id).first()
    if not department:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Department not found"
        )
    update_data = department_in.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(department, key, value)
    db.commit()
    db.refresh(department)
    return department


@router.delete("/{dept_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_department(
    dept_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.ADMIN]))
):
    department = db.query(Department).filter(Department.id == dept_id).first()
    if not department:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Department not found"
        )
    has_staff = db.query(User).filter(User.department_id == dept_id).first()
    if has_staff:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot delete department with existing staff members"
        )
    has_tasks = db.query(RepairTask).filter(RepairTask.department_id == dept_id).first()
    if has_tasks:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot delete department with existing tasks"
        )
    db.delete(department)
    db.commit()
