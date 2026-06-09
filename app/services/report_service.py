from typing import List, Optional, Dict, Any
from sqlalchemy.orm import Session
from sqlalchemy import func, and_, extract
from datetime import datetime, date, timedelta
from io import BytesIO
import pandas as pd
from app.models import (
    MonthlyReport, Department, RepairTask, CleaningTask,
    LinenOrder, LinenInventory, MealOrder, WasteTransportTask,
    WasteRecord, PatrolTask, SecurityIncident, TaskStatus, Priority
)


class ReportService:
    def __init__(self, db: Session):
        self.db = db

    def generate_monthly_report(self, month: str, department_id: int) -> MonthlyReport:
        year, month_num = map(int, month.split("-"))

        repair_stats = self._calculate_repair_stats(year, month_num, department_id)
        cleaning_stats = self._calculate_cleaning_stats(year, month_num, department_id)
        linen_stats = self._calculate_linen_stats(year, month_num, department_id)
        meal_stats = self._calculate_meal_stats(year, month_num, department_id)
        waste_stats = self._calculate_waste_stats(year, month_num, department_id)
        security_stats = self._calculate_security_stats(year, month_num, department_id)

        overall_score = self._calculate_overall_score(
            repair_stats, cleaning_stats, linen_stats, meal_stats, waste_stats, security_stats
        )

        report = MonthlyReport(
            report_month=month,
            department_id=department_id,
            repair_stats=repair_stats,
            cleaning_stats=cleaning_stats,
            linen_stats=linen_stats,
            meal_stats=meal_stats,
            waste_stats=waste_stats,
            security_stats=security_stats,
            overall_score=overall_score
        )

        self.db.add(report)
        self.db.commit()
        self.db.refresh(report)
        return report

    def generate_all_department_reports(self, month: str) -> List[MonthlyReport]:
        departments = self.db.query(Department).all()
        reports = []
        for dept in departments:
            existing = self.db.query(MonthlyReport).filter(
                MonthlyReport.report_month == month,
                MonthlyReport.department_id == dept.id
            ).first()
            if not existing:
                report = self.generate_monthly_report(month, dept.id)
                reports.append(report)
        return reports

    def _calculate_repair_stats(self, year: int, month: int, dept_id: int) -> Dict[str, Any]:
        base_query = self.db.query(RepairTask).filter(
            func.extract('year', RepairTask.created_at) == year,
            func.extract('month', RepairTask.created_at) == month,
            RepairTask.department_id == dept_id
        )

        total = base_query.count()
        completed = base_query.filter(RepairTask.status == TaskStatus.COMPLETED).count()
        pending = base_query.filter(RepairTask.status.in_(
            [TaskStatus.PENDING, TaskStatus.ASSIGNED, TaskStatus.ACCEPTED, TaskStatus.IN_PROGRESS]
        )).count()
        escalated = base_query.filter(RepairTask.escalation_level > 0).count()
        cancelled = base_query.filter(RepairTask.status == TaskStatus.CANCELLED).count()

        avg_duration_minutes = 0
        completed_tasks = base_query.filter(
            RepairTask.status == TaskStatus.COMPLETED,
            RepairTask.completed_at.isnot(None)
        ).all()

        if completed_tasks:
            durations = []
            for task in completed_tasks:
                if task.started_at and task.completed_at:
                    duration = (task.completed_at - task.started_at).total_seconds() / 60
                    durations.append(duration)
            if durations:
                avg_duration_minutes = sum(durations) / len(durations)

        avg_satisfaction = self.db.query(func.avg(RepairTask.satisfaction_score)).filter(
            func.extract('year', RepairTask.created_at) == year,
            func.extract('month', RepairTask.created_at) == month,
            RepairTask.department_id == dept_id,
            RepairTask.satisfaction_score.isnot(None)
        ).scalar() or 0

        priority_breakdown = {}
        for priority in Priority:
            count = base_query.filter(RepairTask.priority == priority).count()
            priority_breakdown[priority.value] = count

        completion_rate = (completed / total * 100) if total > 0 else 0

        return {
            "total_tasks": total,
            "completed": completed,
            "pending": pending,
            "escalated": escalated,
            "cancelled": cancelled,
            "completion_rate": round(completion_rate, 2),
            "avg_processing_minutes": round(avg_duration_minutes, 2),
            "avg_satisfaction": round(float(avg_satisfaction), 2),
            "priority_breakdown": priority_breakdown,
            "on_time_rate": round(((completed - escalated) / total * 100) if total > 0 else 0, 2)
        }

    def _calculate_cleaning_stats(self, year: int, month: int, dept_id: int) -> Dict[str, Any]:
        base_query = self.db.query(CleaningTask).filter(
            func.extract('year', CleaningTask.created_at) == year,
            func.extract('month', CleaningTask.created_at) == month,
            CleaningTask.department_id == dept_id
        )

        total = base_query.count()
        completed = base_query.filter(CleaningTask.status == TaskStatus.COMPLETED).count()
        temporary = base_query.filter(CleaningTask.is_temporary == True).count()

        total_work_hours = self.db.query(func.sum(CleaningTask.work_hours)).filter(
            func.extract('year', CleaningTask.created_at) == year,
            func.extract('month', CleaningTask.created_at) == month,
            CleaningTask.department_id == dept_id,
            CleaningTask.status == TaskStatus.COMPLETED
        ).scalar() or 0

        avg_quality = self.db.query(func.avg(CleaningTask.quality_score)).filter(
            func.extract('year', CleaningTask.created_at) == year,
            func.extract('month', CleaningTask.created_at) == month,
            CleaningTask.department_id == dept_id,
            CleaningTask.quality_score.isnot(None)
        ).scalar() or 0

        area_cleaned = self.db.query(func.sum(CleaningTask.area_to_clean)).filter(
            func.extract('year', CleaningTask.created_at) == year,
            func.extract('month', CleaningTask.created_at) == month,
            CleaningTask.department_id == dept_id,
            CleaningTask.status == TaskStatus.COMPLETED
        ).scalar() or 0

        satisfaction_rate = round(float(avg_quality) / 5 * 100, 2) if avg_quality > 0 else 0

        return {
            "total_tasks": total,
            "completed": completed,
            "temporary_tasks": temporary,
            "routine_tasks": total - temporary,
            "completion_rate": round((completed / total * 100) if total > 0 else 0, 2),
            "total_work_hours": round(float(total_work_hours), 2),
            "avg_quality_score": round(float(avg_quality), 2),
            "satisfaction_rate": satisfaction_rate,
            "total_area_cleaned_sqm": round(float(area_cleaned), 2),
            "avg_area_per_hour": round(float(area_cleaned) / float(total_work_hours), 2) if total_work_hours > 0 else 0
        }

    def _calculate_linen_stats(self, year: int, month: int, dept_id: int) -> Dict[str, Any]:
        base_query = self.db.query(LinenOrder).filter(
            func.extract('year', LinenOrder.created_at) == year,
            func.extract('month', LinenOrder.created_at) == month,
            LinenOrder.department_id == dept_id
        )

        total_orders = base_query.count()
        completed = base_query.filter(LinenOrder.status == TaskStatus.COMPLETED).count()
        anomalous = base_query.filter(LinenOrder.anomaly_detected == True).count()

        total_items_requested = 0
        total_items_delivered = 0
        for order in base_query.all():
            for item in order.items or []:
                total_items_requested += item.get("quantity", 0)
                if order.status == TaskStatus.COMPLETED:
                    total_items_delivered += item.get("quantity", 0)

        inventory = self.db.query(LinenInventory).filter(
            LinenInventory.department_id == dept_id
        ).all()

        total_inventory = sum(inv.total_quantity for inv in inventory)
        in_laundry = sum(inv.in_laundry for inv in inventory)
        turnover_rate = (total_items_delivered / total_inventory * 12) if total_inventory > 0 else 0

        avg_turnaround_hours = 0
        completed_with_times = base_query.filter(
            LinenOrder.status == TaskStatus.COMPLETED,
            LinenOrder.picked_up_dirty_at.isnot(None),
            LinenOrder.returned_from_laundry_at.isnot(None)
        ).all()

        if completed_with_times:
            turnarounds = []
            for order in completed_with_times:
                turnaround = (order.returned_from_laundry_at - order.picked_up_dirty_at).total_seconds() / 3600
                turnarounds.append(turnaround)
            avg_turnaround_hours = sum(turnarounds) / len(turnarounds)

        return {
            "total_orders": total_orders,
            "completed": completed,
            "anomalous": anomalous,
            "total_items_requested": total_items_requested,
            "total_items_delivered": total_items_delivered,
            "current_inventory": total_inventory,
            "in_laundry": in_laundry,
            "turnover_rate": round(turnover_rate, 2),
            "avg_turnaround_hours": round(avg_turnaround_hours, 2),
            "on_time_delivery_rate": round(((completed - anomalous) / total_orders * 100) if total_orders > 0 else 0, 2)
        }

    def _calculate_meal_stats(self, year: int, month: int, dept_id: int) -> Dict[str, Any]:
        base_query = self.db.query(MealOrder).filter(
            func.extract('year', MealOrder.created_at) == year,
            func.extract('month', MealOrder.created_at) == month,
            MealOrder.department_id == dept_id
        )

        total_orders = base_query.count()
        completed = base_query.filter(MealOrder.status == TaskStatus.COMPLETED).count()
        overdue = base_query.filter(MealOrder.is_overdue == True).count()

        total_amount = self.db.query(func.sum(MealOrder.total_amount)).filter(
            func.extract('year', MealOrder.created_at) == year,
            func.extract('month', MealOrder.created_at) == month,
            MealOrder.department_id == dept_id
        ).scalar() or 0

        avg_satisfaction = self.db.query(func.avg(MealOrder.satisfaction_score)).filter(
            func.extract('year', MealOrder.created_at) == year,
            func.extract('month', MealOrder.created_at) == month,
            MealOrder.department_id == dept_id,
            MealOrder.satisfaction_score.isnot(None)
        ).scalar() or 0

        avg_delivery_minutes = 0
        deliveries_with_times = base_query.filter(
            MealOrder.status == TaskStatus.COMPLETED,
            MealOrder.expected_delivery_time.isnot(None),
            MealOrder.delivered_at.isnot(None)
        ).all()

        if deliveries_with_times:
            times = []
            for order in deliveries_with_times:
                delivery_time = (order.delivered_at - order.created_at).total_seconds() / 60
                times.append(delivery_time)
            avg_delivery_minutes = sum(times) / len(times)

        on_time_rate = ((completed - overdue) / total_orders * 100) if total_orders > 0 else 0

        return {
            "total_orders": total_orders,
            "completed": completed,
            "overdue": overdue,
            "total_revenue": round(float(total_amount), 2),
            "avg_order_value": round(float(total_amount) / completed, 2) if completed > 0 else 0,
            "avg_satisfaction": round(float(avg_satisfaction), 2),
            "avg_delivery_minutes": round(avg_delivery_minutes, 2),
            "on_time_rate": round(on_time_rate, 2)
        }

    def _calculate_waste_stats(self, year: int, month: int, dept_id: int) -> Dict[str, Any]:
        base_query = self.db.query(WasteRecord).filter(
            func.extract('year', WasteRecord.recorded_at) == year,
            func.extract('month', WasteRecord.recorded_at) == month,
            WasteRecord.department_id == dept_id
        )

        total_records = base_query.count()
        total_weight = self.db.query(func.sum(WasteRecord.weight_kg)).filter(
            func.extract('year', WasteRecord.recorded_at) == year,
            func.extract('month', WasteRecord.recorded_at) == month,
            WasteRecord.department_id == dept_id
        ).scalar() or 0

        tasks_query = self.db.query(WasteTransportTask).filter(
            func.extract('year', WasteTransportTask.created_at) == year,
            func.extract('month', WasteTransportTask.created_at) == month,
            WasteTransportTask.department_ids.op('@>')(f"[{dept_id}]")
        )

        total_tasks = tasks_query.count()
        completed_tasks = tasks_query.filter(WasteTransportTask.status == TaskStatus.COMPLETED).count()

        waste_type_breakdown = {}
        from app.models import WasteType
        for waste_type in WasteType:
            weight = self.db.query(func.sum(WasteRecord.weight_kg)).filter(
                func.extract('year', WasteRecord.recorded_at) == year,
                func.extract('month', WasteRecord.recorded_at) == month,
                WasteRecord.department_id == dept_id,
                WasteRecord.waste_type == waste_type
            ).scalar() or 0
            waste_type_breakdown[waste_type.value] = round(float(weight), 2)

        return {
            "total_records": total_records,
            "total_weight_kg": round(float(total_weight), 2),
            "avg_weight_per_record": round(float(total_weight) / total_records, 2) if total_records > 0 else 0,
            "total_transport_tasks": total_tasks,
            "completed_tasks": completed_tasks,
            "completion_rate": round((completed_tasks / total_tasks * 100) if total_tasks > 0 else 0, 2),
            "waste_type_breakdown": waste_type_breakdown
        }

    def _calculate_security_stats(self, year: int, month: int, dept_id: int) -> Dict[str, Any]:
        tasks_query = self.db.query(PatrolTask).join(PatrolRoute).filter(
            func.extract('year', PatrolTask.created_at) == year,
            func.extract('month', PatrolTask.created_at) == month,
            PatrolRoute.departments.any(id=dept_id)
        )

        total_patrols = tasks_query.count()
        completed = tasks_query.filter(PatrolTask.status == TaskStatus.COMPLETED).count()
        with_incidents = tasks_query.filter(PatrolTask.incident_detected == True).count()

        incidents = self.db.query(SecurityIncident).filter(
            func.extract('year', SecurityIncident.reported_at) == year,
            func.extract('month', SecurityIncident.reported_at) == month,
            SecurityIncident.location.op('->>')('department_id') == str(dept_id)
        ).all()

        incident_types = {}
        for inc in incidents:
            incident_types[inc.incident_type] = incident_types.get(inc.incident_type, 0) + 1

        avg_checkpoints_visited = 0
        completed_tasks = tasks_query.filter(PatrolTask.status == TaskStatus.COMPLETED).all()
        if completed_tasks:
            checkpoints = []
            for task in completed_tasks:
                checkpoints.append(len(task.checkpoints_visited or []))
            avg_checkpoints_visited = sum(checkpoints) / len(checkpoints)

        return {
            "total_patrols": total_patrols,
            "completed": completed,
            "completion_rate": round((completed / total_patrols * 100) if total_patrols > 0 else 0, 2),
            "incident_count": len(incidents),
            "incidents_with_tasks": with_incidents,
            "incident_types": incident_types,
            "avg_checkpoints_visited": round(avg_checkpoints_visited, 2),
            "resolved_incidents": sum(1 for inc in incidents if inc.resolved)
        }

    def _calculate_overall_score(self, *stats) -> float:
        weights = {
            "repair": 0.20,
            "cleaning": 0.15,
            "linen": 0.15,
            "meal": 0.15,
            "waste": 0.15,
            "security": 0.20
        }

        scores = []
        repair_stats = stats[0]
        cleaning_stats = stats[1]
        linen_stats = stats[2]
        meal_stats = stats[3]
        waste_stats = stats[4]
        security_stats = stats[5]

        repair_score = (
            repair_stats.get("completion_rate", 0) * 0.4 +
            repair_stats.get("on_time_rate", 0) * 0.3 +
            repair_stats.get("avg_satisfaction", 0) * 20 * 0.3
        ) * weights["repair"]
        scores.append(repair_score)

        cleaning_score = (
            cleaning_stats.get("completion_rate", 0) * 0.5 +
            cleaning_stats.get("satisfaction_rate", 0) * 0.5
        ) * weights["cleaning"]
        scores.append(cleaning_score)

        linen_score = (
            linen_stats.get("on_time_delivery_rate", 0) * 0.6 +
            (min(linen_stats.get("turnover_rate", 0), 100)) * 0.4
        ) * weights["linen"]
        scores.append(linen_score)

        meal_score = (
            meal_stats.get("on_time_rate", 0) * 0.5 +
            meal_stats.get("avg_satisfaction", 0) * 20 * 0.5
        ) * weights["meal"]
        scores.append(meal_score)

        waste_score = waste_stats.get("completion_rate", 0) * weights["waste"]
        scores.append(waste_score)

        security_score = (
            security_stats.get("completion_rate", 0) * 0.6 +
            max(0, 100 - security_stats.get("incident_count", 0) * 10) * 0.4
        ) * weights["security"]
        scores.append(security_score)

        return round(sum(scores), 2)

    def export_report_to_excel(self, report_ids: List[int]) -> BytesIO:
        reports = self.db.query(MonthlyReport).filter(MonthlyReport.id.in_(report_ids)).all()

        output = BytesIO()

        with pd.ExcelWriter(output, engine='openpyxl') as writer:
            summary_data = []
            for report in reports:
                dept = self.db.query(Department).filter(Department.id == report.department_id).first()
                summary_data.append({
                    "Department": dept.name if dept else f"Dept {report.department_id}",
                    "Month": report.report_month,
                    "Overall Score": report.overall_score,
                    "Repair Completion %": report.repair_stats.get("completion_rate", 0) if report.repair_stats else 0,
                    "Repair Avg Duration (min)": report.repair_stats.get("avg_processing_minutes", 0) if report.repair_stats else 0,
                    "Cleaning Satisfaction %": report.cleaning_stats.get("satisfaction_rate", 0) if report.cleaning_stats else 0,
                    "Linen Turnover Rate": report.linen_stats.get("turnover_rate", 0) if report.linen_stats else 0,
                    "Meal On-Time Rate %": report.meal_stats.get("on_time_rate", 0) if report.meal_stats else 0,
                    "Waste Total (kg)": report.waste_stats.get("total_weight_kg", 0) if report.waste_stats else 0,
                    "Security Incidents": report.security_stats.get("incident_count", 0) if report.security_stats else 0
                })

            if summary_data:
                pd.DataFrame(summary_data).to_excel(writer, sheet_name="Summary", index=False)

            if reports:
                for sheet_name, stat_key in [
                    ("Repairs", "repair_stats"),
                    ("Cleaning", "cleaning_stats"),
                    ("Linen", "linen_stats"),
                    ("Meals", "meal_stats"),
                    ("Waste", "waste_stats"),
                    ("Security", "security_stats")
                ]:
                    sheet_data = []
                    for report in reports:
                        dept = self.db.query(Department).filter(Department.id == report.department_id).first()
                        stats = getattr(report, stat_key) or {}
                        row = {"Department": dept.name if dept else f"Dept {report.department_id}"}
                        row.update(stats)
                        sheet_data.append(row)

                    if sheet_data:
                        pd.DataFrame(sheet_data).to_excel(writer, sheet_name=sheet_name, index=False)

        output.seek(0)
        return output

    def get_department_comparison(self, month: str) -> List[Dict[str, Any]]:
        reports = self.db.query(MonthlyReport).filter(
            MonthlyReport.report_month == month
        ).all()

        comparison = []
        for report in reports:
            dept = self.db.query(Department).filter(Department.id == report.department_id).first()
            comparison.append({
                "department_id": dept.id if dept else report.department_id,
                "department_name": dept.name if dept else f"Department {report.department_id}",
                "overall_score": report.overall_score,
                "repair_stats": report.repair_stats,
                "cleaning_stats": report.cleaning_stats,
                "linen_stats": report.linen_stats,
                "meal_stats": report.meal_stats,
                "waste_stats": report.waste_stats,
                "security_stats": report.security_stats
            })

        return sorted(comparison, key=lambda x: x["overall_score"] or 0, reverse=True)
