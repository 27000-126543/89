from sqlalchemy import (
    Column, Integer, String, Float, DateTime, Boolean, Text,
    ForeignKey, Enum, JSON, ARRAY, Date, Time
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.database import Base
import enum


class UserRole(str, enum.Enum):
    ADMIN = "admin"
    DEPARTMENT_HEAD = "department_head"
    MAINTENANCE_WORKER = "maintenance_worker"
    CLEANER = "cleaner"
    LAUNDRY_WORKER = "laundry_worker"
    KITCHEN_STAFF = "kitchen_staff"
    DELIVERY_STAFF = "delivery_staff"
    WASTE_WORKER = "waste_worker"
    SECURITY_GUARD = "security_guard"
    SECURITY_CAPTAIN = "security_captain"
    LOGISTICS_SUPERVISOR = "logistics_supervisor"
    HOSPITAL_STAFF = "hospital_staff"


class Priority(str, enum.Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"


class TaskStatus(str, enum.Enum):
    PENDING = "pending"
    ASSIGNED = "assigned"
    ACCEPTED = "accepted"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    ESCALATED = "escalated"
    OVERDUE = "overdue"


class RepairType(str, enum.Enum):
    PLUMBING = "plumbing"
    ELECTRICAL = "electrical"
    HVAC = "hvac"
    CARPENTRY = "carpentry"
    MEDICAL_EQUIPMENT = "medical_equipment"
    FURNITURE = "furniture"
    OTHER = "other"


class WasteType(str, enum.Enum):
    INFECTIOUS = "infectious"
    PATHOLOGICAL = "pathological"
    SHARP = "sharp"
    PHARMACEUTICAL = "pharmaceutical"
    CHEMICAL = "chemical"
    GENERAL = "general"


class LinensType(str, enum.Enum):
    BED_SHEET = "bed_sheet"
    PILLOWCASE = "pillowcase"
    GOWN = "gown"
    TOWEL = "towel"
    BLANKET = "blanket"
    OPERATING_ROOM = "operating_room"


class AlertType(str, enum.Enum):
    TASK_ESCALATION = "task_escalation"
    TASK_OVERDUE = "task_overdue"
    LOW_STOCK = "low_stock"
    LAUNDRY_DELAY = "laundry_delay"
    SECURITY_INCIDENT = "security_incident"
    WASTE_OVERFLOW = "waste_overflow"
    DELIVERY_DELAY = "delivery_delay"
    SYSTEM_ALERT = "system_alert"


class AlertSeverity(str, enum.Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(50), unique=True, index=True, nullable=False)
    email = Column(String(100), unique=True, index=True, nullable=False)
    hashed_password = Column(String(255), nullable=False)
    full_name = Column(String(100), nullable=False)
    phone = Column(String(20))
    role = Column(Enum(UserRole), nullable=False)
    department_id = Column(Integer, ForeignKey("departments.id"))
    skill_tags = Column(ARRAY(String), default=list)
    is_active = Column(Boolean, default=True)
    current_location = Column(JSON)
    fcm_token = Column(String(255))
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    department = relationship("Department", back_populates="staff")
    repair_tasks = relationship("RepairTask", foreign_keys="RepairTask.assigned_to", back_populates="assignee")
    cleaning_tasks = relationship("CleaningTask", foreign_keys="CleaningTask.assigned_to", back_populates="assignee")
    delivery_tasks = relationship("DeliveryTask", foreign_keys="DeliveryTask.assigned_to", back_populates="assignee")
    waste_tasks = relationship("WasteTransportTask", foreign_keys="WasteTransportTask.assigned_to", back_populates="assignee")
    patrol_tasks = relationship("PatrolTask", foreign_keys="PatrolTask.assigned_to", back_populates="assignee")
    received_alerts = relationship("Alert", back_populates="recipient")
    submitted_repairs = relationship("RepairTask", foreign_keys="RepairTask.submitted_by", back_populates="submitter")


class Department(Base):
    __tablename__ = "departments"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), unique=True, nullable=False)
    code = Column(String(20), unique=True, nullable=False)
    floor = Column(Integer, nullable=False)
    building = Column(String(50))
    area_sqm = Column(Float, nullable=False)
    daily_foot_traffic = Column(Integer, default=0)
    risk_level = Column(Integer, default=1)
    contact_person = Column(String(100))
    contact_phone = Column(String(20))
    location_coords = Column(JSON)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    staff = relationship("User", back_populates="department")
    repair_tasks = relationship("RepairTask", back_populates="department")
    cleaning_tasks = relationship("CleaningTask", back_populates="department")
    linen_orders = relationship("LinenOrder", back_populates="department")
    meal_orders = relationship("MealOrder", back_populates="department")
    waste_records = relationship("WasteRecord", back_populates="department")
    patrol_routes = relationship("PatrolRoute", secondary="patrol_route_departments", back_populates="departments")
    reports = relationship("MonthlyReport", back_populates="department")


class RepairTask(Base):
    __tablename__ = "repair_tasks"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(200), nullable=False)
    description = Column(Text)
    repair_type = Column(Enum(RepairType), nullable=False)
    priority = Column(Enum(Priority), default=Priority.MEDIUM)
    status = Column(Enum(TaskStatus), default=TaskStatus.PENDING)
    fault_images = Column(ARRAY(String), default=list)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=False)
    location_detail = Column(String(200))
    submitted_by = Column(Integer, ForeignKey("users.id"))
    assigned_to = Column(Integer, ForeignKey("users.id"))
    accepted_at = Column(DateTime(timezone=True))
    started_at = Column(DateTime(timezone=True))
    completed_at = Column(DateTime(timezone=True))
    estimated_completion = Column(DateTime(timezone=True))
    escalation_level = Column(Integer, default=0)
    escalation_at = Column(DateTime(timezone=True))
    resolution = Column(Text)
    parts_used = Column(JSON)
    labor_hours = Column(Float, default=0)
    satisfaction_score = Column(Integer)
    feedback = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    department = relationship("Department", back_populates="repair_tasks")
    assignee = relationship("User", foreign_keys=[assigned_to], back_populates="repair_tasks")
    submitter = relationship("User", foreign_keys=[submitted_by], back_populates="submitted_repairs")
    audit_logs = relationship("TaskAuditLog", back_populates="repair_task")


class CleaningTask(Base):
    __tablename__ = "cleaning_tasks"

    id = Column(Integer, primary_key=True, index=True)
    task_date = Column(Date, nullable=False)
    time_slot = Column(String(50))
    cleaning_type = Column(String(50), nullable=False)
    priority = Column(Enum(Priority), default=Priority.LOW)
    status = Column(Enum(TaskStatus), default=TaskStatus.PENDING)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=False)
    area_to_clean = Column(Float)
    assigned_to = Column(Integer, ForeignKey("users.id"))
    accepted_at = Column(DateTime(timezone=True))
    started_at = Column(DateTime(timezone=True))
    completed_at = Column(DateTime(timezone=True))
    work_hours = Column(Float, default=0)
    quality_score = Column(Integer)
    is_temporary = Column(Boolean, default=False)
    notes = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    department = relationship("Department", back_populates="cleaning_tasks")
    assignee = relationship("User", back_populates="cleaning_tasks")
    audit_logs = relationship("TaskAuditLog", back_populates="cleaning_task")


class LinenInventory(Base):
    __tablename__ = "linen_inventories"

    id = Column(Integer, primary_key=True, index=True)
    linen_type = Column(Enum(LinensType), nullable=False)
    total_quantity = Column(Integer, default=0)
    clean_available = Column(Integer, default=0)
    in_use = Column(Integer, default=0)
    in_laundry = Column(Integer, default=0)
    damaged = Column(Integer, default=0)
    department_id = Column(Integer, ForeignKey("departments.id"))
    min_stock_level = Column(Integer, default=10)
    last_updated = Column(DateTime(timezone=True), onupdate=func.now())
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class LinenOrder(Base):
    __tablename__ = "linen_orders"

    id = Column(Integer, primary_key=True, index=True)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=False)
    requested_by = Column(Integer, ForeignKey("users.id"))
    status = Column(Enum(TaskStatus), default=TaskStatus.PENDING)
    priority = Column(Enum(Priority), default=Priority.MEDIUM)
    items = Column(JSON, nullable=False)
    delivery_schedule = Column(DateTime(timezone=True))
    delivered_at = Column(DateTime(timezone=True))
    picked_up_dirty_at = Column(DateTime(timezone=True))
    sent_to_laundry_at = Column(DateTime(timezone=True))
    returned_from_laundry_at = Column(DateTime(timezone=True))
    laundry_status = Column(String(50), default="pending")
    washing_batch_id = Column(String(100))
    anomaly_detected = Column(Boolean, default=False)
    anomaly_note = Column(Text)
    notes = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    department = relationship("Department", back_populates="linen_orders")
    audit_logs = relationship("TaskAuditLog", back_populates="linen_order")


class LaundryCenter(Base):
    __tablename__ = "laundry_centers"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False)
    capacity_per_day = Column(Integer, nullable=False)
    current_load = Column(Integer, default=0)
    operating_hours = Column(JSON)
    status = Column(String(20), default="operational")
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class WashingBatch(Base):
    __tablename__ = "washing_batches"

    id = Column(Integer, primary_key=True, index=True)
    batch_code = Column(String(50), unique=True, nullable=False)
    laundry_center_id = Column(Integer, ForeignKey("laundry_centers.id"))
    items = Column(JSON, nullable=False)
    total_count = Column(Integer, nullable=False)
    status = Column(String(50), default="washing")
    temperature = Column(Float)
    detergent_type = Column(String(50))
    started_at = Column(DateTime(timezone=True))
    drying_completed_at = Column(DateTime(timezone=True))
    folding_completed_at = Column(DateTime(timezone=True))
    completed_at = Column(DateTime(timezone=True))
    expected_completion = Column(DateTime(timezone=True))
    quality_check_passed = Column(Boolean)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class MealMenu(Base):
    __tablename__ = "meal_menus"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False)
    description = Column(Text)
    price = Column(Float, nullable=False)
    category = Column(String(50))
    image_url = Column(String(255))
    is_available = Column(Boolean, default=True)
    dietary_labels = Column(ARRAY(String), default=list)
    preparation_time_min = Column(Integer, default=15)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class MealOrder(Base):
    __tablename__ = "meal_orders"

    id = Column(Integer, primary_key=True, index=True)
    order_no = Column(String(50), unique=True, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=False)
    items = Column(JSON, nullable=False)
    total_amount = Column(Float, nullable=False)
    status = Column(Enum(TaskStatus), default=TaskStatus.PENDING)
    delivery_address = Column(String(200))
    contact_phone = Column(String(20))
    expected_delivery_time = Column(DateTime(timezone=True))
    assigned_to = Column(Integer, ForeignKey("users.id"))
    route_optimized = Column(Boolean, default=False)
    route_sequence = Column(Integer)
    accepted_at = Column(DateTime(timezone=True))
    departed_at = Column(DateTime(timezone=True))
    delivered_at = Column(DateTime(timezone=True))
    delivery_status = Column(String(50))
    is_overdue = Column(Boolean, default=False)
    reminder_sent = Column(Boolean, default=False)
    satisfaction_score = Column(Integer)
    feedback = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    department = relationship("Department", back_populates="meal_orders")
    assignee = relationship("User", back_populates="delivery_tasks")
    delivery_task = relationship("DeliveryTask", back_populates="meal_order", uselist=False)


class DeliveryTask(Base):
    __tablename__ = "delivery_tasks"

    id = Column(Integer, primary_key=True, index=True)
    meal_order_id = Column(Integer, ForeignKey("meal_orders.id"), nullable=False)
    assigned_to = Column(Integer, ForeignKey("users.id"))
    status = Column(Enum(TaskStatus), default=TaskStatus.PENDING)
    route = Column(JSON)
    current_location = Column(JSON)
    estimated_arrival = Column(DateTime(timezone=True))
    started_at = Column(DateTime(timezone=True))
    completed_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    meal_order = relationship("MealOrder", back_populates="delivery_task")
    assignee = relationship("User", foreign_keys=[assigned_to], back_populates="delivery_tasks")
    audit_logs = relationship("TaskAuditLog", back_populates="delivery_task")


class WasteRecord(Base):
    __tablename__ = "waste_records"

    id = Column(Integer, primary_key=True, index=True)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=False)
    waste_type = Column(Enum(WasteType), nullable=False)
    weight_kg = Column(Float, nullable=False)
    container_id = Column(String(50))
    recorded_by = Column(Integer, ForeignKey("users.id"))
    is_full = Column(Boolean, default=False)
    needs_pickup = Column(Boolean, default=False)
    recorded_at = Column(DateTime(timezone=True), server_default=func.now())

    department = relationship("Department", back_populates="waste_records")


class WasteTransportTask(Base):
    __tablename__ = "waste_transport_tasks"

    id = Column(Integer, primary_key=True, index=True)
    task_code = Column(String(50), unique=True, nullable=False)
    waste_type = Column(Enum(WasteType), nullable=False)
    status = Column(Enum(TaskStatus), default=TaskStatus.PENDING)
    priority = Column(Enum(Priority), default=Priority.MEDIUM)
    department_ids = Column(ARRAY(Integer), default=list)
    total_weight_kg = Column(Float, default=0)
    vehicle_id = Column(Integer, ForeignKey("waste_vehicles.id"))
    assigned_to = Column(Integer, ForeignKey("users.id"))
    disposal_center_id = Column(Integer, ForeignKey("disposal_centers.id"))
    route = Column(JSON)
    current_location = Column(JSON)
    current_weight = Column(Float, default=0)
    started_at = Column(DateTime(timezone=True))
    pickup_completed_at = Column(DateTime(timezone=True))
    delivered_at = Column(DateTime(timezone=True))
    completed_at = Column(DateTime(timezone=True))
    temperature = Column(Float)
    seal_numbers = Column(ARRAY(String), default=list)
    incident_reported = Column(Boolean, default=False)
    incident_note = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    vehicle = relationship("WasteVehicle", back_populates="tasks")
    disposal_center = relationship("DisposalCenter", back_populates="tasks")
    assignee = relationship("User", back_populates="waste_tasks")
    audit_logs = relationship("TaskAuditLog", back_populates="waste_task")


class WasteVehicle(Base):
    __tablename__ = "waste_vehicles"

    id = Column(Integer, primary_key=True, index=True)
    plate_number = Column(String(20), unique=True, nullable=False)
    vehicle_type = Column(String(50))
    capacity_kg = Column(Float, nullable=False)
    current_load = Column(Float, default=0)
    status = Column(String(20), default="available")
    current_location = Column(JSON)
    last_maintenance = Column(Date)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    tasks = relationship("WasteTransportTask", back_populates="vehicle")


class DisposalCenter(Base):
    __tablename__ = "disposal_centers"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False)
    address = Column(String(255))
    accepted_waste_types = Column(ARRAY(String), default=list)
    current_capacity = Column(Float, default=0)
    max_capacity = Column(Float, nullable=False)
    status = Column(String(20), default="operational")
    operating_hours = Column(JSON)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    tasks = relationship("WasteTransportTask", back_populates="disposal_center")


class PatrolRoute(Base):
    __tablename__ = "patrol_routes"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False)
    description = Column(Text)
    checkpoints = Column(JSON, nullable=False)
    estimated_duration_min = Column(Integer)
    risk_level = Column(Integer, default=1)
    schedule_type = Column(String(50), default="daily")
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    departments = relationship("Department", secondary="patrol_route_departments", back_populates="patrol_routes")
    tasks = relationship("PatrolTask", back_populates="route")


class PatrolRouteDepartment(Base):
    __tablename__ = "patrol_route_departments"

    patrol_route_id = Column(Integer, ForeignKey("patrol_routes.id"), primary_key=True)
    department_id = Column(Integer, ForeignKey("departments.id"), primary_key=True)


class PatrolTask(Base):
    __tablename__ = "patrol_tasks"

    id = Column(Integer, primary_key=True, index=True)
    task_code = Column(String(50), unique=True, nullable=False)
    patrol_route_id = Column(Integer, ForeignKey("patrol_routes.id"), nullable=False)
    assigned_to = Column(Integer, ForeignKey("users.id"))
    status = Column(Enum(TaskStatus), default=TaskStatus.PENDING)
    scheduled_start = Column(DateTime(timezone=True))
    actual_start = Column(DateTime(timezone=True))
    completed_at = Column(DateTime(timezone=True))
    checkpoints_visited = Column(JSON, default=list)
    current_checkpoint_index = Column(Integer, default=0)
    current_location = Column(JSON)
    incident_detected = Column(Boolean, default=False)
    incident_reports = Column(JSON, default=list)
    notes = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    route = relationship("PatrolRoute", back_populates="tasks")
    assignee = relationship("User", back_populates="patrol_tasks")
    audit_logs = relationship("TaskAuditLog", back_populates="patrol_task")


class SecurityIncident(Base):
    __tablename__ = "security_incidents"

    id = Column(Integer, primary_key=True, index=True)
    patrol_task_id = Column(Integer, ForeignKey("patrol_tasks.id"))
    incident_type = Column(String(100), nullable=False)
    description = Column(Text)
    severity = Column(Enum(AlertSeverity), default=AlertSeverity.WARNING)
    location = Column(JSON)
    reported_by = Column(Integer, ForeignKey("users.id"))
    reported_at = Column(DateTime(timezone=True), server_default=func.now())
    resolved = Column(Boolean, default=False)
    resolved_at = Column(DateTime(timezone=True))
    resolution_note = Column(Text)
    images = Column(ARRAY(String), default=list)


class Alert(Base):
    __tablename__ = "alerts"

    id = Column(Integer, primary_key=True, index=True)
    alert_type = Column(Enum(AlertType), nullable=False)
    severity = Column(Enum(AlertSeverity), default=AlertSeverity.WARNING)
    title = Column(String(200), nullable=False)
    message = Column(Text)
    related_task_type = Column(String(50))
    related_task_id = Column(Integer)
    recipient_id = Column(Integer, ForeignKey("users.id"))
    department_id = Column(Integer, ForeignKey("departments.id"))
    is_read = Column(Boolean, default=False)
    read_at = Column(DateTime(timezone=True))
    extra_data = Column(JSON)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    recipient = relationship("User", back_populates="received_alerts")


class TaskAuditLog(Base):
    __tablename__ = "task_audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    repair_task_id = Column(Integer, ForeignKey("repair_tasks.id"))
    cleaning_task_id = Column(Integer, ForeignKey("cleaning_tasks.id"))
    linen_order_id = Column(Integer, ForeignKey("linen_orders.id"))
    delivery_task_id = Column(Integer, ForeignKey("delivery_tasks.id"))
    waste_task_id = Column(Integer, ForeignKey("waste_transport_tasks.id"))
    patrol_task_id = Column(Integer, ForeignKey("patrol_tasks.id"))
    action = Column(String(100), nullable=False)
    old_status = Column(String(50))
    new_status = Column(String(50))
    performed_by = Column(Integer, ForeignKey("users.id"))
    notes = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    repair_task = relationship("RepairTask", back_populates="audit_logs")
    cleaning_task = relationship("CleaningTask", back_populates="audit_logs")
    linen_order = relationship("LinenOrder", back_populates="audit_logs")
    delivery_task = relationship("DeliveryTask", back_populates="audit_logs")
    waste_task = relationship("WasteTransportTask", back_populates="audit_logs")
    patrol_task = relationship("PatrolTask", back_populates="audit_logs")


class MonthlyReport(Base):
    __tablename__ = "monthly_reports"

    id = Column(Integer, primary_key=True, index=True)
    report_month = Column(String(7), nullable=False)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=False)
    repair_stats = Column(JSON)
    cleaning_stats = Column(JSON)
    linen_stats = Column(JSON)
    meal_stats = Column(JSON)
    waste_stats = Column(JSON)
    security_stats = Column(JSON)
    overall_score = Column(Float)
    generated_at = Column(DateTime(timezone=True), server_default=func.now())

    department = relationship("Department", back_populates="reports")
