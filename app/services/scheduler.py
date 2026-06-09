from typing import List, Optional, Dict, Any, Tuple
from sqlalchemy.orm import Session
from sqlalchemy import and_, or_, func
from datetime import datetime, timedelta
from app.models import (
    User, UserRole, RepairTask, RepairType, CleaningTask,
    Department, LinenOrder, LinenInventory, LinensType,
    LaundryCenter, WashingBatch, MealOrder, DeliveryTask,
    WasteRecord, WasteTransportTask, WasteVehicle, DisposalCenter,
    PatrolRoute, PatrolTask, SecurityIncident, Alert, AlertType,
    AlertSeverity, TaskStatus, Priority, TaskAuditLog
)
from app.config import settings
import math


class IntelligentScheduler:
    def __init__(self, db: Session):
        self.db = db

    def auto_assign_repair_task(self, task: RepairTask) -> Optional[User]:
        skill_map = {
            RepairType.PLUMBING: ["plumbing", "pipe", "water"],
            RepairType.ELECTRICAL: ["electrical", "wiring", "circuit"],
            RepairType.HVAC: ["hvac", "air_conditioning", "ventilation"],
            RepairType.CARPENTRY: ["carpentry", "woodwork", "furniture_repair"],
            RepairType.MEDICAL_EQUIPMENT: ["medical_equipment", "biomedical", "device_repair"],
            RepairType.FURNITURE: ["furniture", "carpentry", "assembly"],
            RepairType.OTHER: ["general", "handyman"]
        }
        required_skills = skill_map.get(task.repair_type, ["general"])

        available_workers = self.db.query(User).filter(
            User.role == UserRole.MAINTENANCE_WORKER,
            User.is_active == True
        ).all()

        scored_workers = []
        for worker in available_workers:
            score = 0.0

            skill_match = len(set(required_skills) & set(worker.skill_tags or []))
            score += skill_match * 2.0

            active_tasks = self.db.query(RepairTask).filter(
                RepairTask.assigned_to == worker.id,
                RepairTask.status.in_([TaskStatus.ASSIGNED, TaskStatus.ACCEPTED, TaskStatus.IN_PROGRESS])
            ).count()
            score -= active_tasks * 0.5

            if worker.department_id and worker.department_id == task.department_id:
                score += 1.0

            completed_count = self.db.query(RepairTask).filter(
                RepairTask.assigned_to == worker.id,
                RepairTask.status == TaskStatus.COMPLETED
            ).count()
            score += min(completed_count * 0.1, 2.0)

            scored_workers.append((score, worker))

        scored_workers.sort(key=lambda x: x[0], reverse=True)

        if scored_workers and scored_workers[0][0] > 0:
            best_worker = scored_workers[0][1]
            task.assigned_to = best_worker.id
            task.status = TaskStatus.ASSIGNED

            self._create_audit_log(
                task_type="repair",
                task_id=task.id,
                action="auto_assign",
                old_status=TaskStatus.PENDING.value,
                new_status=TaskStatus.ASSIGNED.value,
                performed_by=None,
                notes=f"Auto-assigned to {best_worker.full_name} (score: {scored_workers[0][0]:.2f})"
            )

            self.db.commit()
            return best_worker
        return None

    def check_repair_escalation(self, task: RepairTask) -> bool:
        if task.status in [TaskStatus.COMPLETED, TaskStatus.CANCELLED]:
            return False

        time_since_created = datetime.utcnow() - task.created_at.replace(tzinfo=None)
        escalation_minutes = settings.REPAIR_ESCALATION_MINUTES

        urgency_multiplier = {
            Priority.LOW: 4,
            Priority.MEDIUM: 2,
            Priority.HIGH: 1,
            Priority.URGENT: 0.5
        }

        actual_threshold = escalation_minutes * urgency_multiplier.get(task.priority, 2)
        escalation_level = task.escalation_level or 0
        threshold_for_current_level = actual_threshold * (2 ** escalation_level)

        if time_since_created.total_seconds() / 60 > threshold_for_current_level:
            if task.status == TaskStatus.PENDING:
                self.auto_assign_repair_task(task)
                if task.status == TaskStatus.PENDING:
                    task.status = TaskStatus.ESCALATED
                    task.escalation_level = escalation_level + 1
                    task.escalation_at = datetime.utcnow()
                    self._notify_logistics_supervisor(task, "repair")
                    self._create_alert(task, "repair", AlertType.TASK_ESCALATION)
                    return True
            elif task.status == TaskStatus.ASSIGNED and not task.accepted_at:
                task.status = TaskStatus.ESCALATED
                task.escalation_level = escalation_level + 1
                task.escalation_at = datetime.utcnow()
                self.auto_assign_repair_task(task)
                self._notify_logistics_supervisor(task, "repair")
                self._create_alert(task, "repair", AlertType.TASK_ESCALATION)
                return True

        return False

    def generate_daily_cleaning_tasks(self) -> List[CleaningTask]:
        today = datetime.utcnow().date()
        existing_tasks = self.db.query(CleaningTask).filter(
            CleaningTask.task_date == today
        ).all()
        existing_dept_ids = {t.department_id for t in existing_tasks}

        departments = self.db.query(Department).all()
        new_tasks = []

        for dept in departments:
            if dept.id in existing_dept_ids:
                continue

            cleaning_frequency = self._calculate_cleaning_frequency(dept)

            for i, slot in enumerate(cleaning_frequency):
                area_coefficient = dept.area_sqm / 100.0
                work_hours = max(0.5, area_coefficient * 0.5)

                task = CleaningTask(
                    task_date=today,
                    time_slot=slot,
                    cleaning_type="routine",
                    priority=Priority.LOW if i == 0 else Priority.MEDIUM,
                    department_id=dept.id,
                    area_to_clean=dept.area_sqm,
                    work_hours=work_hours,
                    is_temporary=False
                )

                self.auto_assign_cleaning_task(task)
                new_tasks.append(task)

        self.db.add_all(new_tasks)
        self.db.commit()
        return new_tasks

    def _calculate_cleaning_frequency(self, dept: Department) -> List[str]:
        base_slots = ["08:00-10:00"]
        traffic_level = dept.daily_foot_traffic or 0
        risk_level = dept.risk_level or 1

        if traffic_level > 500 or risk_level >= 4:
            base_slots = ["08:00-10:00", "14:00-16:00", "20:00-22:00"]
        elif traffic_level > 200 or risk_level >= 3:
            base_slots = ["08:00-10:00", "16:00-18:00"]
        elif traffic_level > 100 or risk_level >= 2:
            base_slots = ["08:00-10:00", "14:00-16:00"]

        return base_slots

    def auto_assign_cleaning_task(self, task: CleaningTask) -> Optional[User]:
        available_cleaners = self.db.query(User).filter(
            User.role == UserRole.CLEANER,
            User.is_active == True
        ).all()

        scored_cleaners = []
        for cleaner in available_cleaners:
            score = 0.0

            overlapping_tasks = self.db.query(CleaningTask).filter(
                CleaningTask.assigned_to == cleaner.id,
                CleaningTask.status.in_([TaskStatus.ASSIGNED, TaskStatus.ACCEPTED, TaskStatus.IN_PROGRESS]),
                CleaningTask.task_date == task.task_date,
                CleaningTask.time_slot == task.time_slot
            ).count()

            if overlapping_tasks > 0:
                continue

            active_tasks = self.db.query(CleaningTask).filter(
                CleaningTask.assigned_to == cleaner.id,
                CleaningTask.status.in_([TaskStatus.ASSIGNED, TaskStatus.ACCEPTED, TaskStatus.IN_PROGRESS])
            ).count()
            score -= active_tasks * 0.5

            if cleaner.department_id and cleaner.department_id == task.department_id:
                score += 2.0

            avg_quality = self.db.query(func.avg(CleaningTask.quality_score)).filter(
                CleaningTask.assigned_to == cleaner.id,
                CleaningTask.status == TaskStatus.COMPLETED,
                CleaningTask.quality_score.isnot(None)
            ).scalar()
            if avg_quality:
                score += avg_quality * 0.2

            scored_cleaners.append((score, cleaner))

        scored_cleaners.sort(key=lambda x: x[0], reverse=True)

        if scored_cleaners:
            best_cleaner = scored_cleaners[0][1]
            task.assigned_to = best_cleaner.id
            task.status = TaskStatus.ASSIGNED
            return best_cleaner
        return None

    def generate_linen_task(self, order: LinenOrder) -> bool:
        department = self.db.query(Department).filter(
            Department.id == order.department_id
        ).first()

        for item in order.items:
            linen_type = item.get("linen_type")
            quantity = item.get("quantity", 0)

            inventory = self.db.query(LinenInventory).filter(
                LinenInventory.linen_type == linen_type,
                LinenInventory.department_id == order.department_id
            ).first()

            if not inventory:
                inventory = LinenInventory(
                    linen_type=linen_type,
                    department_id=order.department_id,
                    total_quantity=quantity * 3,
                    clean_available=quantity * 2,
                    in_use=quantity,
                    in_laundry=0,
                    damaged=0,
                    min_stock_level=quantity
                )
                self.db.add(inventory)
                continue

            if inventory.clean_available < quantity:
                shortage = quantity - inventory.clean_available
                self._create_low_stock_alert(inventory, department, shortage)

        laundry_centers = self.db.query(LaundryCenter).filter(
            LaundryCenter.status == "operational"
        ).all()

        if laundry_centers:
            total_items = sum(item.get("quantity", 0) for item in order.items)
            best_center = min(
                laundry_centers,
                key=lambda c: (c.current_load + total_items) / c.capacity_per_day
            )

            if (best_center.current_load + total_items) <= best_center.capacity_per_day:
                batch_code = f"BATCH-{datetime.utcnow().strftime('%Y%m%d')}-{order.id}"
                batch = WashingBatch(
                    batch_code=batch_code,
                    laundry_center_id=best_center.id,
                    items=order.items,
                    total_count=total_items,
                    status="pending",
                    expected_completion=datetime.utcnow() + timedelta(hours=settings.LAUNDRY_CYCLE_HOURS)
                )
                self.db.add(batch)
                best_center.current_load += total_items
                order.washing_batch_id = batch_code

        order.status = TaskStatus.ASSIGNED
        self.db.commit()
        return True

    def check_laundry_anomalies(self, batch: WashingBatch) -> bool:
        if not batch.expected_completion:
            return False

        if batch.status not in ["completed"] and datetime.utcnow() > batch.expected_completion.replace(tzinfo=None):
            orders = self.db.query(LinenOrder).filter(
                LinenOrder.washing_batch_id == batch.batch_code
            ).all()

            for order in orders:
                order.anomaly_detected = True
                order.anomaly_note = f"Laundry batch {batch.batch_code} delayed"
                order.laundry_status = "delayed"

                self._create_alert(order, "linen", AlertType.LAUNDRY_DELAY)

            self.db.commit()
            return True
        return False

    def optimize_delivery_routes(self) -> List[DeliveryTask]:
        pending_orders = self.db.query(MealOrder).filter(
            MealOrder.status == TaskStatus.PENDING,
            MealOrder.assigned_to.is_(None)
        ).all()

        if not pending_orders:
            return []

        departments = {}
        for order in pending_orders:
            dept_id = order.department_id
            if dept_id not in departments:
                departments[dept_id] = []
            departments[dept_id].append(order)

        delivery_staff = self.db.query(User).filter(
            User.role == UserRole.DELIVERY_STAFF,
            User.is_active == True
        ).all()

        delivery_tasks = []
        staff_index = 0

        for dept_id, orders in departments.items():
            department = self.db.query(Department).filter(Department.id == dept_id).first()
            if not department:
                continue

            if staff_index >= len(delivery_staff):
                staff_index = 0

            staff = delivery_staff[staff_index]
            staff_index += 1

            sorted_orders = sorted(
                orders,
                key=lambda o: (o.department.floor, o.department.code)
            )

            for idx, order in enumerate(sorted_orders):
                delivery_task = DeliveryTask(
                    meal_order_id=order.id,
                    assigned_to=staff.id,
                    status=TaskStatus.ASSIGNED,
                    route_sequence=idx + 1,
                    route_optimized=True
                )

                order.assigned_to = staff.id
                order.status = TaskStatus.ASSIGNED
                order.route_optimized = True
                order.route_sequence = idx + 1

                est_delivery = datetime.utcnow() + timedelta(minutes=15 + idx * 10)
                order.expected_delivery_time = est_delivery
                delivery_task.estimated_arrival = est_delivery

                self.db.add(delivery_task)
                delivery_tasks.append(delivery_task)

        self.db.commit()
        return delivery_tasks

    def check_delivery_overdue(self, order: MealOrder) -> bool:
        if order.status in [TaskStatus.COMPLETED, TaskStatus.CANCELLED, TaskStatus.OVERDUE]:
            return False

        if not order.expected_delivery_time:
            return False

        time_overdue = datetime.utcnow() - order.expected_delivery_time.replace(tzinfo=None)

        if time_overdue.total_seconds() / 60 > settings.DELIVERY_TIMEOUT_MINUTES:
            order.status = TaskStatus.OVERDUE
            order.is_overdue = True

            if not order.reminder_sent:
                order.reminder_sent = True
                self._create_alert(order, "delivery", AlertType.DELIVERY_DELAY)

            self.db.commit()
            return True
        return False

    def generate_waste_transport_task(self, waste_type: WasteType) -> Optional[WasteTransportTask]:
        pending_records = self.db.query(WasteRecord).filter(
            WasteRecord.waste_type == waste_type,
            WasteRecord.needs_pickup == True
        ).all()

        if not pending_records:
            return None

        total_weight = sum(r.weight_kg for r in pending_records)

        if total_weight < settings.WASTE_PICKUP_THRESHOLD_KG:
            urgent = any(r.is_full for r in pending_records)
            if not urgent:
                return None

        dept_ids = list({r.department_id for r in pending_records})

        available_vehicles = self.db.query(WasteVehicle).filter(
            WasteVehicle.status == "available",
            WasteVehicle.capacity_kg >= total_weight
        ).all()

        if not available_vehicles:
            available_vehicles = self.db.query(WasteVehicle).filter(
                WasteVehicle.status == "available"
            ).all()

        if not available_vehicles:
            return None

        vehicle = available_vehicles[0]

        disposal_centers = self.db.query(DisposalCenter).filter(
            DisposalCenter.status == "operational",
            DisposalCenter.accepted_waste_types.contains([waste_type.value])
        ).all()

        if not disposal_centers:
            return None

        disposal_center = min(
            disposal_centers,
            key=lambda c: c.current_capacity / c.max_capacity
        )

        available_workers = self.db.query(User).filter(
            User.role == UserRole.WASTE_WORKER,
            User.is_active == True
        ).all()

        worker = available_workers[0] if available_workers else None

        task_code = f"WASTE-{datetime.utcnow().strftime('%Y%m%d%H%M')}"

        route = self._calculate_waste_route(dept_ids, disposal_center.id)

        task = WasteTransportTask(
            task_code=task_code,
            waste_type=waste_type,
            status=TaskStatus.ASSIGNED,
            priority=Priority.URGENT if any(r.is_full for r in pending_records) else Priority.MEDIUM,
            department_ids=dept_ids,
            total_weight_kg=total_weight,
            vehicle_id=vehicle.id,
            assigned_to=worker.id if worker else None,
            disposal_center_id=disposal_center.id,
            route=route
        )

        vehicle.status = "in_use"
        vehicle.current_load = total_weight
        disposal_center.current_capacity += total_weight

        for record in pending_records:
            record.needs_pickup = False

        self.db.add(task)
        self.db.commit()
        return task

    def _calculate_waste_route(self, dept_ids: List[int], disposal_center_id: int) -> List[Dict[str, Any]]:
        departments = self.db.query(Department).filter(Department.id.in_(dept_ids)).all()
        disposal_center = self.db.query(DisposalCenter).filter(
            DisposalCenter.id == disposal_center_id
        ).first()

        departments.sort(key=lambda d: d.floor)

        route = []
        for dept in departments:
            route.append({
                "type": "pickup",
                "department_id": dept.id,
                "department_name": dept.name,
                "floor": dept.floor,
                "coords": dept.location_coords
            })

        if disposal_center:
            route.append({
                "type": "delivery",
                "center_id": disposal_center.id,
                "center_name": disposal_center.name,
                "address": disposal_center.address
            })

        return route

    def check_waste_pickup_needed(self) -> List[WasteTransportTask]:
        waste_types = [WasteType.INFECTIOUS, WasteType.PATHOLOGICAL, WasteType.SHARP,
                       WasteType.PHARMACEUTICAL, WasteType.CHEMICAL, WasteType.GENERAL]

        tasks = []
        for waste_type in waste_types:
            task = self.generate_waste_transport_task(waste_type)
            if task:
                tasks.append(task)
        return tasks

    def generate_patrol_route(self, departments: List[Department]) -> PatrolRoute:
        risk_scores = {}
        for dept in departments:
            incident_count = self.db.query(SecurityIncident).filter(
                SecurityIncident.location.op('->>')('department_id') == str(dept.id),
                SecurityIncident.reported_at >= datetime.utcnow() - timedelta(days=30)
            ).count()
            risk_scores[dept.id] = dept.risk_level + incident_count * 0.5

        sorted_depts = sorted(departments, key=lambda d: risk_scores.get(d.id, 0), reverse=True)

        checkpoints = []
        for dept in sorted_depts:
            checkpoints.append({
                "department_id": dept.id,
                "department_name": dept.name,
                "floor": dept.floor,
                "coords": dept.location_coords,
                "required_check": True,
                "estimated_time_min": max(5, dept.area_sqm // 100 * 2)
            })

        total_minutes = sum(cp.get("estimated_time_min", 5) for cp in checkpoints)

        route_name = f"Patrol Route - {datetime.utcnow().strftime('%Y-%m-%d')}"

        route = PatrolRoute(
            name=route_name,
            description="Auto-generated patrol route based on risk assessment",
            checkpoints=checkpoints,
            estimated_duration_min=total_minutes,
            risk_level=max(risk_scores.values()) if risk_scores else 1,
            schedule_type="daily",
            is_active=True
        )

        self.db.add(route)
        for dept in departments:
            route.departments.append(dept)

        self.db.commit()
        return route

    def generate_daily_patrol_tasks(self) -> List[PatrolTask]:
        today = datetime.utcnow().date()

        active_routes = self.db.query(PatrolRoute).filter(
            PatrolRoute.is_active == True
        ).all()

        if not active_routes:
            all_depts = self.db.query(Department).all()
            route = self.generate_patrol_route(all_depts)
            active_routes = [route]

        available_guards = self.db.query(User).filter(
            User.role == UserRole.SECURITY_GUARD,
            User.is_active == True
        ).all()

        tasks = []
        guard_index = 0

        for route in active_routes:
            existing_task = self.db.query(PatrolTask).filter(
                PatrolTask.patrol_route_id == route.id,
                func.date(PatrolTask.scheduled_start) == today
            ).first()

            if existing_task:
                continue

            if guard_index >= len(available_guards):
                guard_index = 0

            guard = available_guards[guard_index]
            guard_index += 1

            for time_slot in ["00:00", "08:00", "16:00"]:
                hour, minute = map(int, time_slot.split(":"))
                scheduled_start = datetime.utcnow().replace(
                    hour=hour, minute=minute, second=0, microsecond=0
                )

                task_code = f"PATROL-{datetime.utcnow().strftime('%Y%m%d')}-{route.id}-{time_slot.replace(':', '')}"

                task = PatrolTask(
                    task_code=task_code,
                    patrol_route_id=route.id,
                    assigned_to=guard.id,
                    status=TaskStatus.ASSIGNED,
                    scheduled_start=scheduled_start
                )

                self.db.add(task)
                tasks.append(task)

        self.db.commit()
        return tasks

    def check_patrol_incidents(self, task: PatrolTask) -> List[SecurityIncident]:
        if not task.incident_reports:
            return []

        incidents = []
        for report in task.incident_reports:
            if report.get("is_incident", False):
                incident = SecurityIncident(
                    patrol_task_id=task.id,
                    incident_type=report.get("type", "other"),
                    description=report.get("description", ""),
                    severity=AlertSeverity(report.get("severity", "warning")),
                    location=report.get("location"),
                    reported_by=task.assigned_to,
                    images=report.get("images", [])
                )
                self.db.add(incident)
                incidents.append(incident)

                self._notify_security_captain(incident)
                self._create_alert(incident, "security", AlertType.SECURITY_INCIDENT)

                task.incident_detected = True

        self.db.commit()
        return incidents

    def _notify_logistics_supervisor(self, task, task_type: str):
        supervisors = self.db.query(User).filter(
            User.role == UserRole.LOGISTICS_SUPERVISOR,
            User.is_active == True
        ).all()

        for supervisor in supervisors:
            alert = Alert(
                alert_type=AlertType.TASK_ESCALATION,
                severity=AlertSeverity.WARNING,
                title=f"Escalated {task_type} task",
                message=f"{task_type.capitalize()} task #{task.id} has been escalated. Please review.",
                related_task_type=task_type,
                related_task_id=task.id,
                recipient_id=supervisor.id
            )
            self.db.add(alert)

    def _notify_security_captain(self, incident: SecurityIncident):
        captains = self.db.query(User).filter(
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
            self.db.add(alert)

    def _create_alert(self, entity, task_type: str, alert_type: AlertType):
        severity_map = {
            Priority.LOW: AlertSeverity.INFO,
            Priority.MEDIUM: AlertSeverity.WARNING,
            Priority.HIGH: AlertSeverity.ERROR,
            Priority.URGENT: AlertSeverity.CRITICAL
        }

        dept_admins = self.db.query(User).filter(
            User.department_id == getattr(entity, 'department_id', None),
            User.role.in_([UserRole.DEPARTMENT_HEAD, UserRole.ADMIN]),
            User.is_active == True
        ).all()

        severity = severity_map.get(getattr(entity, 'priority', Priority.MEDIUM), AlertSeverity.WARNING)

        for admin in dept_admins:
            alert = Alert(
                alert_type=alert_type,
                severity=severity,
                title=f"{task_type.capitalize()} Task Alert",
                message=f"{task_type.capitalize()} task #{entity.id} requires attention.",
                related_task_type=task_type,
                related_task_id=entity.id,
                recipient_id=admin.id,
                department_id=getattr(entity, 'department_id', None)
            )
            self.db.add(alert)

    def _create_low_stock_alert(self, inventory: LinenInventory, department: Department, shortage: int):
        alert = Alert(
            alert_type=AlertType.LOW_STOCK,
            severity=AlertSeverity.WARNING,
            title=f"Low Linen Stock: {inventory.linen_type.value}",
            message=f"Department {department.name} has shortage of {shortage} {inventory.linen_type.value}",
            related_task_type="linen",
            department_id=department.id
        )
        self.db.add(alert)

    def _create_audit_log(
        self,
        task_type: str,
        task_id: int,
        action: str,
        old_status: str,
        new_status: str,
        performed_by: Optional[int],
        notes: str = None
    ):
        log = TaskAuditLog(
            action=action,
            old_status=old_status,
            new_status=new_status,
            performed_by=performed_by,
            notes=notes
        )

        task_id_field = f"{task_type}_task_id"
        if task_type == "linen":
            log.linen_order_id = task_id
        elif task_type == "delivery":
            log.delivery_task_id = task_id
        elif task_type == "waste":
            log.waste_task_id = task_id
        elif task_type == "patrol":
            log.patrol_task_id = task_id
        elif task_type == "cleaning":
            log.cleaning_task_id = task_id
        else:
            log.repair_task_id = task_id

        self.db.add(log)
