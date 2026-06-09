from pydantic import BaseModel, Field, EmailStr, field_validator
from typing import Optional, List, Dict, Any
from datetime import datetime, date
from app.models import (
    UserRole, Priority, TaskStatus, RepairType, WasteType,
    LinensType, AlertType, AlertSeverity
)
import re


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class TokenData(BaseModel):
    username: Optional[str] = None
    user_id: Optional[int] = None
    role: Optional[UserRole] = None


class UserBase(BaseModel):
    username: str = Field(..., min_length=3, max_length=50)
    email: EmailStr
    full_name: str = Field(..., min_length=2, max_length=100)
    phone: Optional[str] = None
    role: UserRole
    department_id: Optional[int] = None
    skill_tags: Optional[List[str]] = []

    @field_validator('phone')
    @classmethod
    def validate_phone(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        if not re.match(r'^1[3-9]\d{9}$', v):
            raise ValueError('Invalid phone number format')
        return v


class UserCreate(UserBase):
    password: str = Field(..., min_length=6, max_length=100)


class UserUpdate(BaseModel):
    email: Optional[EmailStr] = None
    full_name: Optional[str] = None
    phone: Optional[str] = None
    department_id: Optional[int] = None
    skill_tags: Optional[List[str]] = None
    is_active: Optional[bool] = None
    fcm_token: Optional[str] = None
    current_location: Optional[Dict[str, Any]] = None


class UserResponse(UserBase):
    id: int
    is_active: bool
    created_at: datetime
    department: Optional[Dict[str, Any]] = None

    class Config:
        from_attributes = True


class LoginRequest(BaseModel):
    username: str
    password: str


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str = Field(..., min_length=6)


class DepartmentBase(BaseModel):
    name: str
    code: str
    floor: int
    building: Optional[str] = None
    area_sqm: float
    daily_foot_traffic: Optional[int] = 0
    risk_level: Optional[int] = 1
    contact_person: Optional[str] = None
    contact_phone: Optional[str] = None
    location_coords: Optional[Dict[str, Any]] = None


class DepartmentCreate(DepartmentBase):
    pass


class DepartmentUpdate(BaseModel):
    name: Optional[str] = None
    code: Optional[str] = None
    floor: Optional[int] = None
    building: Optional[str] = None
    area_sqm: Optional[float] = None
    daily_foot_traffic: Optional[int] = None
    risk_level: Optional[int] = None
    contact_person: Optional[str] = None
    contact_phone: Optional[str] = None
    location_coords: Optional[Dict[str, Any]] = None


class DepartmentResponse(DepartmentBase):
    id: int
    created_at: datetime

    class Config:
        from_attributes = True


class RepairTaskBase(BaseModel):
    title: str
    description: Optional[str] = None
    repair_type: RepairType
    priority: Priority = Priority.MEDIUM
    department_id: int
    location_detail: Optional[str] = None
    fault_images: Optional[List[str]] = []


class RepairTaskCreate(RepairTaskBase):
    submitted_by: Optional[int] = None


class RepairTaskUpdate(BaseModel):
    status: Optional[TaskStatus] = None
    assigned_to: Optional[int] = None
    resolution: Optional[str] = None
    parts_used: Optional[Dict[str, Any]] = None
    labor_hours: Optional[float] = None
    satisfaction_score: Optional[int] = None
    feedback: Optional[str] = None


class RepairTaskResponse(RepairTaskBase):
    id: int
    status: TaskStatus
    submitted_by: Optional[int] = None
    assigned_to: Optional[int] = None
    accepted_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    escalation_level: int
    escalation_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class RepairTaskAssignRequest(BaseModel):
    worker_id: int
    estimated_completion: Optional[datetime] = None


class CleaningTaskBase(BaseModel):
    task_date: date
    time_slot: Optional[str] = None
    cleaning_type: str
    priority: Priority = Priority.LOW
    department_id: int
    area_to_clean: Optional[float] = None
    is_temporary: bool = False
    notes: Optional[str] = None


class CleaningTaskCreate(CleaningTaskBase):
    pass


class CleaningTaskUpdate(BaseModel):
    status: Optional[TaskStatus] = None
    assigned_to: Optional[int] = None
    work_hours: Optional[float] = None
    quality_score: Optional[int] = None
    notes: Optional[str] = None


class CleaningTaskResponse(CleaningTaskBase):
    id: int
    status: TaskStatus
    assigned_to: Optional[int] = None
    accepted_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    work_hours: float
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class LinenOrderItem(BaseModel):
    linen_type: LinensType
    quantity: int


class LinenOrderBase(BaseModel):
    department_id: int
    items: List[LinenOrderItem]
    priority: Priority = Priority.MEDIUM
    delivery_schedule: Optional[datetime] = None
    notes: Optional[str] = None


class LinenOrderCreate(LinenOrderBase):
    requested_by: Optional[int] = None


class LinenOrderUpdate(BaseModel):
    status: Optional[TaskStatus] = None
    laundry_status: Optional[str] = None
    delivered_at: Optional[datetime] = None
    picked_up_dirty_at: Optional[datetime] = None
    sent_to_laundry_at: Optional[datetime] = None
    returned_from_laundry_at: Optional[datetime] = None
    anomaly_detected: Optional[bool] = None
    anomaly_note: Optional[str] = None


class LinenInventoryBase(BaseModel):
    linen_type: LinensType
    total_quantity: int = 0
    clean_available: int = 0
    in_use: int = 0
    in_laundry: int = 0
    damaged: int = 0
    department_id: Optional[int] = None
    min_stock_level: int = 10


class LinenInventoryUpdate(BaseModel):
    clean_available: Optional[int] = None
    in_use: Optional[int] = None
    in_laundry: Optional[int] = None
    damaged: Optional[int] = None


class MealMenuBase(BaseModel):
    name: str
    description: Optional[str] = None
    price: float
    category: Optional[str] = None
    image_url: Optional[str] = None
    is_available: bool = True
    dietary_labels: Optional[List[str]] = []
    preparation_time_min: int = 15


class MealMenuCreate(MealMenuBase):
    pass


class MealMenuItem(BaseModel):
    menu_id: int
    quantity: int
    notes: Optional[str] = None


class MealOrderBase(BaseModel):
    items: List[MealMenuItem]
    delivery_address: Optional[str] = None
    contact_phone: Optional[str] = None
    expected_delivery_time: Optional[datetime] = None


class MealOrderCreate(MealOrderBase):
    pass


class MealOrderUpdate(BaseModel):
    status: Optional[TaskStatus] = None
    assigned_to: Optional[int] = None
    delivery_status: Optional[str] = None
    satisfaction_score: Optional[int] = None
    feedback: Optional[str] = None


class DeliveryTaskUpdate(BaseModel):
    status: Optional[TaskStatus] = None
    current_location: Optional[Dict[str, Any]] = None
    estimated_arrival: Optional[datetime] = None


class WasteRecordBase(BaseModel):
    department_id: int
    waste_type: WasteType
    weight_kg: float
    container_id: Optional[str] = None
    is_full: bool = False
    needs_pickup: bool = False


class WasteRecordCreate(WasteRecordBase):
    recorded_by: Optional[int] = None


class WasteTransportTaskBase(BaseModel):
    waste_type: WasteType
    priority: Priority = Priority.MEDIUM
    department_ids: List[int]
    disposal_center_id: Optional[int] = None


class WasteTransportTaskUpdate(BaseModel):
    status: Optional[TaskStatus] = None
    current_location: Optional[Dict[str, Any]] = None
    current_weight: Optional[float] = None
    temperature: Optional[float] = None
    seal_numbers: Optional[List[str]] = None
    incident_reported: Optional[bool] = None
    incident_note: Optional[str] = None


class WasteVehicleBase(BaseModel):
    plate_number: str
    vehicle_type: Optional[str] = None
    capacity_kg: float
    status: str = "available"
    current_location: Optional[Dict[str, Any]] = None


class PatrolRouteBase(BaseModel):
    name: str
    description: Optional[str] = None
    checkpoints: List[Dict[str, Any]]
    estimated_duration_min: Optional[int] = None
    risk_level: int = 1
    schedule_type: str = "daily"
    department_ids: Optional[List[int]] = []


class PatrolRouteCreate(PatrolRouteBase):
    pass


class PatrolTaskUpdate(BaseModel):
    status: Optional[TaskStatus] = None
    current_location: Optional[Dict[str, Any]] = None
    current_checkpoint_index: Optional[int] = None
    checkpoints_visited: Optional[List[Dict[str, Any]]] = None
    incident_detected: Optional[bool] = None
    incident_reports: Optional[List[Dict[str, Any]]] = None


class SecurityIncidentBase(BaseModel):
    incident_type: str
    description: str
    severity: AlertSeverity = AlertSeverity.WARNING
    location: Optional[Dict[str, Any]] = None
    images: Optional[List[str]] = []


class AlertResponse(BaseModel):
    id: int
    alert_type: AlertType
    severity: AlertSeverity
    title: str
    message: Optional[str] = None
    related_task_type: Optional[str] = None
    related_task_id: Optional[int] = None
    is_read: bool
    created_at: datetime

    class Config:
        from_attributes = True


class AlertMarkReadRequest(BaseModel):
    alert_ids: List[int]


class MonthlyReportResponse(BaseModel):
    id: int
    report_month: str
    department_id: int
    department_name: Optional[str] = None
    repair_stats: Optional[Dict[str, Any]] = None
    cleaning_stats: Optional[Dict[str, Any]] = None
    linen_stats: Optional[Dict[str, Any]] = None
    meal_stats: Optional[Dict[str, Any]] = None
    waste_stats: Optional[Dict[str, Any]] = None
    security_stats: Optional[Dict[str, Any]] = None
    overall_score: Optional[float] = None
    generated_at: datetime

    class Config:
        from_attributes = True


class ReportGenerateRequest(BaseModel):
    month: str
    department_ids: Optional[List[int]] = None


class TaskStatsResponse(BaseModel):
    total: int
    pending: int
    in_progress: int
    completed: int
    overdue: int
    cancelled: int


class RealTimeUpdate(BaseModel):
    type: str
    task_type: str
    task_id: int
    status: Optional[str] = None
    message: str
    timestamp: datetime
    data: Optional[Dict[str, Any]] = None


class PaginationParams(BaseModel):
    page: int = Field(1, ge=1)
    page_size: int = Field(20, ge=1, le=100)
    search: Optional[str] = None
    sort_by: Optional[str] = None
    sort_order: Optional[str] = "desc"


class PaginatedResponse(BaseModel):
    items: List[Any]
    total: int
    page: int
    page_size: int
    total_pages: int
