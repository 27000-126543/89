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


router = APIRouter(prefix="/api/meals", tags=["meals"])

ws_manager = WebSocketManager()


@router.get("/menu", response_model=List[MealMenuBase])
def list_menu(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    category: Optional[str] = Query(None, description="Filter by category"),
    available_only: bool = Query(True, description="Show only available items")
):
    query = db.query(MealMenu)
    if category:
        query = query.filter(MealMenu.category == category)
    if available_only:
        query = query.filter(MealMenu.is_available == True)
    menu_items = query.order_by(MealMenu.created_at.desc()).all()
    return menu_items


@router.get("/menu/{item_id}", response_model=MealMenuBase)
def get_menu_item(
    item_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    menu_item = db.query(MealMenu).filter(MealMenu.id == item_id).first()
    if not menu_item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Menu item not found"
        )
    return menu_item


@router.post("/menu", response_model=MealMenuBase, status_code=status.HTTP_201_CREATED)
def create_menu_item(
    menu_in: MealMenuCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.KITCHEN_STAFF, UserRole.ADMIN]))
):
    menu_item = MealMenu(**menu_in.model_dump())
    db.add(menu_item)
    db.commit()
    db.refresh(menu_item)
    return menu_item


@router.put("/menu/{item_id}", response_model=MealMenuBase)
def update_menu_item(
    item_id: int,
    menu_in: MealMenuCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.KITCHEN_STAFF, UserRole.ADMIN]))
):
    menu_item = db.query(MealMenu).filter(MealMenu.id == item_id).first()
    if not menu_item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Menu item not found"
        )
    update_data = menu_in.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(menu_item, key, value)
    db.commit()
    db.refresh(menu_item)
    return menu_item


@router.get("/orders", response_model=List[dict])
def list_orders(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    status: Optional[TaskStatus] = Query(None, description="Filter by status"),
    department_id: Optional[int] = Query(None, description="Filter by department")
):
    query = db.query(MealOrder)
    if status:
        query = query.filter(MealOrder.status == status)
    if department_id:
        query = query.filter(MealOrder.department_id == department_id)
    if current_user.role not in [UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR]:
        query = query.filter(MealOrder.user_id == current_user.id)
    orders = query.order_by(MealOrder.created_at.desc()).all()
    return orders


@router.get("/orders/stats", response_model=TaskStatsResponse)
def get_order_stats(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    query = db.query(MealOrder)
    if current_user.role not in [UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR]:
        query = query.filter(MealOrder.user_id == current_user.id)
    
    total = query.count()
    pending = query.filter(MealOrder.status == TaskStatus.PENDING).count()
    in_progress = query.filter(MealOrder.status.in_([
        TaskStatus.ASSIGNED, TaskStatus.ACCEPTED, TaskStatus.IN_PROGRESS
    ])).count()
    completed = query.filter(MealOrder.status == TaskStatus.COMPLETED).count()
    overdue = query.filter(MealOrder.status == TaskStatus.OVERDUE).count()
    cancelled = query.filter(MealOrder.status == TaskStatus.CANCELLED).count()
    
    return TaskStatsResponse(
        total=total,
        pending=pending,
        in_progress=in_progress,
        completed=completed,
        overdue=overdue,
        cancelled=cancelled
    )


@router.get("/orders/{order_id}", response_model=dict)
def get_order_detail(
    order_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    order = db.query(MealOrder).filter(MealOrder.id == order_id).first()
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )
    if current_user.role not in [UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR] and order.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to view this order"
        )
    return order


@router.post("/orders", response_model=dict, status_code=status.HTTP_201_CREATED)
async def place_order(
    order_in: MealOrderCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    department = db.query(Department).filter(
        Department.id == current_user.department_id
    ).first()
    if not department:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User not assigned to any department"
        )
    
    total_amount = 0
    for item in order_in.items:
        menu_item = db.query(MealMenu).filter(MealMenu.id == item.menu_id).first()
        if not menu_item:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Menu item {item.menu_id} not found"
            )
        if not menu_item.is_available:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Menu item {menu_item.name} is not available"
            )
        total_amount += menu_item.price * item.quantity
    
    order_no = f"ORD-{datetime.utcnow().strftime('%Y%m%d%H%M%S')}-{current_user.id}"
    
    order = MealOrder(
        order_no=order_no,
        user_id=current_user.id,
        department_id=department.id,
        items=[item.model_dump() for item in order_in.items],
        total_amount=total_amount,
        delivery_address=order_in.delivery_address or f"{department.building} {department.floor}楼 {department.name}",
        contact_phone=order_in.contact_phone or current_user.phone,
        expected_delivery_time=order_in.expected_delivery_time
    )
    
    db.add(order)
    db.commit()
    db.refresh(order)
    
    await ws_manager.broadcast_task_update(
        task_type="meal_order",
        task_id=order.id,
        status=order.status.value,
        message=f"New order placed: {order_no}",
        data={"order_no": order_no, "total_amount": total_amount}
    )
    
    return order


@router.put("/orders/{order_id}", response_model=dict)
async def update_order(
    order_id: int,
    order_in: MealOrderUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    order = db.query(MealOrder).filter(MealOrder.id == order_id).first()
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )
    if current_user.role not in [UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR, UserRole.KITCHEN_STAFF] and order.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to update this order"
        )
    
    old_status = order.status.value
    update_data = order_in.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(order, key, value)
    
    db.commit()
    db.refresh(order)
    
    await ws_manager.broadcast_task_update(
        task_type="meal_order",
        task_id=order.id,
        status=order.status.value,
        message=f"Order {order.order_no} updated",
        data={"old_status": old_status, "new_status": order.status.value}
    )
    
    return order


@router.post("/optimize-routes", response_model=List[dict])
async def optimize_routes(
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR, UserRole.KITCHEN_STAFF]))
):
    scheduler = IntelligentScheduler(db)
    delivery_tasks = scheduler.optimize_delivery_routes()
    
    for task in delivery_tasks:
        await ws_manager.broadcast_task_update(
            task_type="delivery_task",
            task_id=task.id,
            status=task.status.value,
            message=f"Delivery task assigned for order #{task.meal_order_id}",
            data={"assigned_to": task.assigned_to, "route_sequence": task.route_sequence}
        )
    
    return delivery_tasks


@router.get("/delivery-tasks", response_model=List[dict])
def list_delivery_tasks(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    status: Optional[TaskStatus] = Query(None, description="Filter by status")
):
    query = db.query(DeliveryTask)
    if status:
        query = query.filter(DeliveryTask.status == status)
    tasks = query.order_by(DeliveryTask.created_at.desc()).all()
    return tasks


@router.get("/delivery-tasks/my", response_model=List[dict])
def get_my_delivery_tasks(
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.DELIVERY_STAFF, UserRole.ADMIN]))
):
    tasks = db.query(DeliveryTask).filter(
        DeliveryTask.assigned_to == current_user.id
    ).order_by(DeliveryTask.created_at.desc()).all()
    return tasks


@router.put("/delivery-tasks/{task_id}", response_model=dict)
async def update_delivery_task(
    task_id: int,
    task_in: DeliveryTaskUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.DELIVERY_STAFF, UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR]))
):
    task = db.query(DeliveryTask).filter(DeliveryTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Delivery task not found"
        )
    if current_user.role == UserRole.DELIVERY_STAFF and task.assigned_to != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to update this task"
        )
    
    update_data = task_in.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(task, key, value)
    
    db.commit()
    db.refresh(task)
    
    if task_in.current_location:
        await ws_manager.broadcast_task_update(
            task_type="delivery_task",
            task_id=task.id,
            status=task.status.value,
            message=f"Delivery location updated for task #{task.id}",
            data={"current_location": task_in.current_location}
        )
    
    return task


@router.post("/delivery-tasks/{task_id}/depart", response_model=dict)
async def mark_departed(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.DELIVERY_STAFF, UserRole.ADMIN]))
):
    task = db.query(DeliveryTask).filter(DeliveryTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Delivery task not found"
        )
    if task.assigned_to != current_user.id and current_user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to update this task"
        )
    
    task.status = TaskStatus.IN_PROGRESS
    task.started_at = datetime.utcnow()
    
    meal_order = task.meal_order
    if meal_order:
        meal_order.status = TaskStatus.IN_PROGRESS
        meal_order.departed_at = datetime.utcnow()
    
    db.commit()
    db.refresh(task)
    
    await ws_manager.broadcast_task_update(
        task_type="delivery_task",
        task_id=task.id,
        status=TaskStatus.IN_PROGRESS.value,
        message=f"Delivery departed for order #{task.meal_order_id}",
        data={"departed_at": task.started_at.isoformat()}
    )
    
    return task


@router.post("/delivery-tasks/{task_id}/deliver", response_model=dict)
async def mark_delivered(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.DELIVERY_STAFF, UserRole.ADMIN]))
):
    task = db.query(DeliveryTask).filter(DeliveryTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Delivery task not found"
        )
    if task.assigned_to != current_user.id and current_user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to update this task"
        )
    
    task.status = TaskStatus.COMPLETED
    task.completed_at = datetime.utcnow()
    
    meal_order = task.meal_order
    if meal_order:
        meal_order.status = TaskStatus.COMPLETED
        meal_order.delivered_at = datetime.utcnow()
    
    db.commit()
    db.refresh(task)
    
    await ws_manager.broadcast_task_update(
        task_type="delivery_task",
        task_id=task.id,
        status=TaskStatus.COMPLETED.value,
        message=f"Order #{task.meal_order_id} delivered successfully",
        data={"delivered_at": task.completed_at.isoformat()}
    )
    
    return task


@router.post("/orders/{order_id}/feedback", response_model=dict)
async def submit_feedback(
    order_id: int,
    feedback: dict,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    order = db.query(MealOrder).filter(MealOrder.id == order_id).first()
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )
    if order.user_id != current_user.id and current_user.role not in [UserRole.ADMIN]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to submit feedback for this order"
        )
    if order.status != TaskStatus.COMPLETED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Can only submit feedback for completed orders"
        )
    
    order.satisfaction_score = feedback.get("satisfaction_score")
    order.feedback = feedback.get("feedback")
    
    db.commit()
    db.refresh(order)
    
    await ws_manager.broadcast_task_update(
        task_type="meal_order",
        task_id=order.id,
        status=order.status.value,
        message=f"Feedback received for order {order.order_no}",
        data={"satisfaction_score": order.satisfaction_score}
    )
    
    return {"message": "Feedback submitted successfully", "order": order}


@router.post("/check-overdue", response_model=dict)
async def check_overdue_deliveries(
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR, UserRole.KITCHEN_STAFF]))
):
    scheduler = IntelligentScheduler(db)
    
    pending_orders = db.query(MealOrder).filter(
        MealOrder.status.notin_([TaskStatus.COMPLETED, TaskStatus.CANCELLED, TaskStatus.OVERDUE])
    ).all()
    
    overdue_count = 0
    for order in pending_orders:
        if scheduler.check_delivery_overdue(order):
            overdue_count += 1
            await ws_manager.broadcast_task_update(
                task_type="meal_order",
                task_id=order.id,
                status=TaskStatus.OVERDUE.value,
                message=f"Order {order.order_no} is overdue",
                data={"is_overdue": True}
            )
    
    return {"message": f"Checked {len(pending_orders)} orders", "overdue_count": overdue_count}
