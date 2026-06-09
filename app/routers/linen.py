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

router = APIRouter(prefix="/api/linen", tags=["linen"])
ws_manager = WebSocketManager()


@router.get("/orders")
def list_linen_orders(
    status: Optional[TaskStatus] = Query(None),
    priority: Optional[Priority] = Query(None),
    department_id: Optional[int] = Query(None),
    laundry_status: Optional[str] = Query(None),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    pagination: PaginationParams = Depends(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    query = db.query(LinenOrder)
    
    if status:
        query = query.filter(LinenOrder.status == status)
    if priority:
        query = query.filter(LinenOrder.priority == priority)
    if department_id:
        query = query.filter(LinenOrder.department_id == department_id)
    if laundry_status:
        query = query.filter(LinenOrder.laundry_status == laundry_status)
    if start_date:
        query = query.filter(LinenOrder.created_at >= start_date)
    if end_date:
        query = query.filter(LinenOrder.created_at <= end_date)
    
    if pagination.sort_by:
        sort_column = getattr(LinenOrder, pagination.sort_by, None)
        if sort_column:
            if pagination.sort_order == "desc":
                query = query.order_by(sort_column.desc())
            else:
                query = query.order_by(sort_column.asc())
    else:
        query = query.order_by(LinenOrder.created_at.desc())
    
    total = query.count()
    offset = (pagination.page - 1) * pagination.page_size
    orders = query.offset(offset).limit(pagination.page_size).all()
    
    return {
        "items": orders,
        "total": total,
        "page": pagination.page,
        "page_size": pagination.page_size,
        "total_pages": (total + pagination.page_size - 1) // pagination.page_size
    }


@router.get("/orders/{order_id}")
def get_order_detail(
    order_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    order = db.query(LinenOrder).filter(LinenOrder.id == order_id).first()
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Linen order not found"
        )
    return order


@router.post("/orders", status_code=status.HTTP_201_CREATED)
def submit_linen_demand(
    order_data: LinenOrderCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([
        UserRole.ADMIN, UserRole.DEPARTMENT_HEAD, UserRole.LOGISTICS_SUPERVISOR, UserRole.HOSPITAL_STAFF
    ]))
):
    items_dict = [item.model_dump() for item in order_data.items]
    
    order = LinenOrder(
        department_id=order_data.department_id,
        requested_by=current_user.id,
        priority=order_data.priority,
        items=items_dict,
        delivery_schedule=order_data.delivery_schedule,
        notes=order_data.notes
    )
    
    db.add(order)
    db.flush()
    
    scheduler = IntelligentScheduler(db)
    scheduler.generate_linen_task(order)
    
    db.commit()
    db.refresh(order)
    
    import asyncio
    asyncio.create_task(ws_manager.broadcast_task_update(
        task_type="linen",
        task_id=order.id,
        status=order.status.value,
        message=f"New linen order submitted for department #{order.department_id}",
        data={
            "order_id": order.id,
            "department_id": order.department_id,
            "items_count": len(order_data.items)
        }
    ))
    
    return order


@router.put("/orders/{order_id}")
def update_order(
    order_id: int,
    order_data: LinenOrderUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    order = db.query(LinenOrder).filter(LinenOrder.id == order_id).first()
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Linen order not found"
        )
    
    old_status = order.status.value
    
    if order_data.status is not None:
        order.status = order_data.status
    if order_data.laundry_status is not None:
        order.laundry_status = order_data.laundry_status
    if order_data.delivered_at is not None:
        order.delivered_at = order_data.delivered_at
    if order_data.picked_up_dirty_at is not None:
        order.picked_up_dirty_at = order_data.picked_up_dirty_at
    if order_data.sent_to_laundry_at is not None:
        order.sent_to_laundry_at = order_data.sent_to_laundry_at
    if order_data.returned_from_laundry_at is not None:
        order.returned_from_laundry_at = order_data.returned_from_laundry_at
    if order_data.anomaly_detected is not None:
        order.anomaly_detected = order_data.anomaly_detected
    if order_data.anomaly_note is not None:
        order.anomaly_note = order_data.anomaly_note
    
    db.commit()
    db.refresh(order)
    
    import asyncio
    asyncio.create_task(ws_manager.broadcast_task_update(
        task_type="linen",
        task_id=order.id,
        status=order.status.value,
        message=f"Linen order #{order.id} updated",
        data={"old_status": old_status, "new_status": order.status.value}
    ))
    
    return order


@router.post("/orders/{order_id}/deliver")
def mark_as_delivered(
    order_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([
        UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR, UserRole.DELIVERY_STAFF
    ]))
):
    order = db.query(LinenOrder).filter(LinenOrder.id == order_id).first()
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Linen order not found"
        )
    
    if order.status not in [TaskStatus.ASSIGNED, TaskStatus.ACCEPTED, TaskStatus.IN_PROGRESS]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot deliver order with status {order.status.value}"
        )
    
    old_status = order.status.value
    order.status = TaskStatus.COMPLETED
    order.delivered_at = datetime.utcnow()
    order.laundry_status = "delivered"
    
    for item in order.items:
        linen_type = item.get("linen_type")
        quantity = item.get("quantity", 0)
        
        inventory = db.query(LinenInventory).filter(
            LinenInventory.linen_type == linen_type,
            LinenInventory.department_id == order.department_id
        ).first()
        
        if inventory:
            inventory.clean_available -= quantity
            inventory.in_use += quantity
    
    db.commit()
    db.refresh(order)
    
    import asyncio
    asyncio.create_task(ws_manager.broadcast_task_update(
        task_type="linen",
        task_id=order.id,
        status=order.status.value,
        message=f"Linen order #{order.id} delivered",
        data={"old_status": old_status, "delivered_at": order.delivered_at.isoformat()}
    ))
    
    return order


@router.post("/orders/{order_id}/pickup-dirty")
def pickup_dirty_linen(
    order_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([
        UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR, UserRole.LAUNDRY_WORKER
    ]))
):
    order = db.query(LinenOrder).filter(LinenOrder.id == order_id).first()
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Linen order not found"
        )
    
    if order.status != TaskStatus.COMPLETED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot pickup dirty linen for order with status {order.status.value}. Must be COMPLETED first."
        )
    
    old_laundry_status = order.laundry_status
    order.picked_up_dirty_at = datetime.utcnow()
    order.laundry_status = "dirty_picked_up"
    
    for item in order.items:
        linen_type = item.get("linen_type")
        quantity = item.get("quantity", 0)
        
        inventory = db.query(LinenInventory).filter(
            LinenInventory.linen_type == linen_type,
            LinenInventory.department_id == order.department_id
        ).first()
        
        if inventory:
            inventory.in_use -= quantity
            inventory.in_laundry += quantity
    
    db.commit()
    db.refresh(order)
    
    import asyncio
    asyncio.create_task(ws_manager.broadcast_task_update(
        task_type="linen",
        task_id=order.id,
        status=order.laundry_status,
        message=f"Dirty linen picked up for order #{order.id}",
        data={
            "old_laundry_status": old_laundry_status,
            "picked_up_at": order.picked_up_dirty_at.isoformat()
        }
    ))
    
    return order


@router.post("/orders/{order_id}/send-laundry")
def send_to_laundry(
    order_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([
        UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR, UserRole.LAUNDRY_WORKER
    ]))
):
    order = db.query(LinenOrder).filter(LinenOrder.id == order_id).first()
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Linen order not found"
        )
    
    if order.laundry_status != "dirty_picked_up":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot send to laundry. Current status: {order.laundry_status}. Must be dirty_picked_up first."
        )
    
    old_laundry_status = order.laundry_status
    order.sent_to_laundry_at = datetime.utcnow()
    order.laundry_status = "in_laundry"
    
    if order.washing_batch_id:
        batch = db.query(WashingBatch).filter(
            WashingBatch.batch_code == order.washing_batch_id
        ).first()
        if batch:
            batch.status = "washing"
            batch.started_at = datetime.utcnow()
    
    db.commit()
    db.refresh(order)
    
    import asyncio
    asyncio.create_task(ws_manager.broadcast_task_update(
        task_type="linen",
        task_id=order.id,
        status=order.laundry_status,
        message=f"Linen sent to laundry for order #{order.id}",
        data={
            "old_laundry_status": old_laundry_status,
            "sent_at": order.sent_to_laundry_at.isoformat(),
            "batch_id": order.washing_batch_id
        }
    ))
    
    return order


@router.post("/orders/{order_id}/return")
def return_from_laundry(
    order_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([
        UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR, UserRole.LAUNDRY_WORKER
    ]))
):
    order = db.query(LinenOrder).filter(LinenOrder.id == order_id).first()
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Linen order not found"
        )
    
    if order.laundry_status != "in_laundry":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot return from laundry. Current status: {order.laundry_status}. Must be in_laundry first."
        )
    
    old_laundry_status = order.laundry_status
    order.returned_from_laundry_at = datetime.utcnow()
    order.laundry_status = "returned"
    
    if order.washing_batch_id:
        batch = db.query(WashingBatch).filter(
            WashingBatch.batch_code == order.washing_batch_id
        ).first()
        if batch:
            batch.status = "completed"
            batch.completed_at = datetime.utcnow()
            batch.quality_check_passed = True
    
    for item in order.items:
        linen_type = item.get("linen_type")
        quantity = item.get("quantity", 0)
        
        inventory = db.query(LinenInventory).filter(
            LinenInventory.linen_type == linen_type,
            LinenInventory.department_id == order.department_id
        ).first()
        
        if inventory:
            inventory.in_laundry -= quantity
            inventory.clean_available += quantity
    
    db.commit()
    db.refresh(order)
    
    import asyncio
    asyncio.create_task(ws_manager.broadcast_task_update(
        task_type="linen",
        task_id=order.id,
        status=order.laundry_status,
        message=f"Linen returned from laundry for order #{order.id}",
        data={
            "old_laundry_status": old_laundry_status,
            "returned_at": order.returned_from_laundry_at.isoformat()
        }
    ))
    
    return order


@router.get("/inventory")
def list_inventory(
    linen_type: Optional[LinensType] = Query(None),
    department_id: Optional[int] = Query(None),
    low_stock_only: Optional[bool] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    query = db.query(LinenInventory)
    
    if linen_type:
        query = query.filter(LinenInventory.linen_type == linen_type)
    if department_id:
        query = query.filter(LinenInventory.department_id == department_id)
    if low_stock_only:
        query = query.filter(LinenInventory.clean_available <= LinenInventory.min_stock_level)
    
    inventory = query.order_by(LinenInventory.linen_type, LinenInventory.department_id).all()
    return inventory


@router.get("/inventory/{linen_type}")
def get_specific_inventory(
    linen_type: LinensType,
    department_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    query = db.query(LinenInventory).filter(LinenInventory.linen_type == linen_type)
    
    if department_id:
        query = query.filter(LinenInventory.department_id == department_id)
    
    inventory = query.all()
    if not inventory:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No inventory found for linen type: {linen_type.value}"
        )
    return inventory


@router.post("/inventory", status_code=status.HTTP_201_CREATED)
def create_inventory_item(
    inventory_data: LinenInventoryBase,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([
        UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR
    ]))
):
    existing = db.query(LinenInventory).filter(
        LinenInventory.linen_type == inventory_data.linen_type,
        LinenInventory.department_id == inventory_data.department_id
    ).first()
    
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Inventory already exists for {inventory_data.linen_type.value} in department {inventory_data.department_id}"
        )
    
    inventory = LinenInventory(
        linen_type=inventory_data.linen_type,
        total_quantity=inventory_data.total_quantity,
        clean_available=inventory_data.clean_available,
        in_use=inventory_data.in_use,
        in_laundry=inventory_data.in_laundry,
        damaged=inventory_data.damaged,
        department_id=inventory_data.department_id,
        min_stock_level=inventory_data.min_stock_level
    )
    
    db.add(inventory)
    db.commit()
    db.refresh(inventory)
    
    import asyncio
    asyncio.create_task(ws_manager.broadcast_task_update(
        task_type="linen",
        task_id=inventory.id,
        status="created",
        message=f"New inventory item created: {inventory.linen_type.value}",
        data={"inventory_id": inventory.id, "linen_type": inventory.linen_type.value}
    ))
    
    return inventory


@router.put("/inventory/{inv_id}")
def update_inventory(
    inv_id: int,
    inventory_data: LinenInventoryUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([
        UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR, UserRole.LAUNDRY_WORKER
    ]))
):
    inventory = db.query(LinenInventory).filter(LinenInventory.id == inv_id).first()
    if not inventory:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Inventory item not found"
        )
    
    old_data = {
        "clean_available": inventory.clean_available,
        "in_use": inventory.in_use,
        "in_laundry": inventory.in_laundry,
        "damaged": inventory.damaged
    }
    
    if inventory_data.clean_available is not None:
        inventory.clean_available = inventory_data.clean_available
    if inventory_data.in_use is not None:
        inventory.in_use = inventory_data.in_use
    if inventory_data.in_laundry is not None:
        inventory.in_laundry = inventory_data.in_laundry
    if inventory_data.damaged is not None:
        inventory.damaged = inventory_data.damaged
    
    inventory.last_updated = datetime.utcnow()
    db.commit()
    db.refresh(inventory)
    
    import asyncio
    asyncio.create_task(ws_manager.broadcast_task_update(
        task_type="linen",
        task_id=inventory.id,
        status="updated",
        message=f"Inventory updated: {inventory.linen_type.value}",
        data={"old_data": old_data, "inventory_id": inventory.id}
    ))
    
    return inventory


@router.get("/batches")
def list_washing_batches(
    status: Optional[str] = Query(None),
    laundry_center_id: Optional[int] = Query(None),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    pagination: PaginationParams = Depends(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    query = db.query(WashingBatch)
    
    if status:
        query = query.filter(WashingBatch.status == status)
    if laundry_center_id:
        query = query.filter(WashingBatch.laundry_center_id == laundry_center_id)
    if start_date:
        query = query.filter(WashingBatch.created_at >= start_date)
    if end_date:
        query = query.filter(WashingBatch.created_at <= end_date)
    
    query = query.order_by(WashingBatch.created_at.desc())
    
    total = query.count()
    offset = (pagination.page - 1) * pagination.page_size
    batches = query.offset(offset).limit(pagination.page_size).all()
    
    return {
        "items": batches,
        "total": total,
        "page": pagination.page,
        "page_size": pagination.page_size,
        "total_pages": (total + pagination.page_size - 1) // pagination.page_size
    }


@router.get("/batches/{batch_id}")
def get_batch_tracking(
    batch_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    batch = db.query(WashingBatch).filter(WashingBatch.id == batch_id).first()
    if not batch:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Washing batch not found"
        )
    
    related_orders = db.query(LinenOrder).filter(
        LinenOrder.washing_batch_id == batch.batch_code
    ).all()
    
    return {
        "batch": batch,
        "related_orders": related_orders
    }


@router.post("/check-anomalies")
def check_laundry_anomalies(
    db: Session = Depends(get_db),
    current_user: User = Depends(RoleChecker([
        UserRole.ADMIN, UserRole.LOGISTICS_SUPERVISOR, UserRole.LAUNDRY_WORKER
    ]))
):
    scheduler = IntelligentScheduler(db)
    active_batches = db.query(WashingBatch).filter(
        WashingBatch.status.notin_(["completed", "cancelled"])
    ).all()
    
    anomalies_found = []
    for batch in active_batches:
        if scheduler.check_laundry_anomalies(batch):
            anomalies_found.append({
                "batch_id": batch.id,
                "batch_code": batch.batch_code,
                "status": batch.status
            })
    
    import asyncio
    for anomaly in anomalies_found:
        asyncio.create_task(ws_manager.broadcast_task_update(
            task_type="linen",
            task_id=anomaly["batch_id"],
            status="anomaly_detected",
            message=f"Anomaly detected in washing batch {anomaly['batch_code']}",
            data=anomaly
        ))
    
    return {
        "message": f"Checked {len(active_batches)} batches",
        "anomalies_found": len(anomalies_found),
        "anomalies": anomalies_found
    }
