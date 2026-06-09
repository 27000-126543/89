from typing import Dict, List, Optional
from fastapi import WebSocket, WebSocketDisconnect
from datetime import datetime
import json


class WebSocketManager:
    _instance: Optional["WebSocketManager"] = None
    _active_connections: Dict[int, List[WebSocket]] = {}
    _all_connections: List[WebSocket] = []

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    async def connect(self, websocket: WebSocket, user_id: Optional[int] = None):
        await websocket.accept()
        self._all_connections.append(websocket)
        if user_id is not None:
            if user_id not in self._active_connections:
                self._active_connections[user_id] = []
            self._active_connections[user_id].append(websocket)

    def disconnect(self, websocket: WebSocket, user_id: Optional[int] = None):
        if websocket in self._all_connections:
            self._all_connections.remove(websocket)
        if user_id is not None and user_id in self._active_connections:
            if websocket in self._active_connections[user_id]:
                self._active_connections[user_id].remove(websocket)
            if not self._active_connections[user_id]:
                del self._active_connections[user_id]

    async def _send_message(self, websocket: WebSocket, message: dict):
        try:
            await websocket.send_text(json.dumps(message, default=str))
        except Exception:
            pass

    async def broadcast_task_update(self, task_type: str, task_id: int, status: str, message: str, data: Optional[dict] = None):
        update_message = {
            "type": "task_update",
            "task_type": task_type,
            "task_id": task_id,
            "status": status,
            "message": message,
            "timestamp": datetime.utcnow().isoformat(),
            "data": data
        }
        for connection in self._all_connections:
            await self._send_message(connection, update_message)

    async def send_user_notification(self, user_id: int, notification_type: str, message: str, data: Optional[dict] = None):
        if user_id in self._active_connections:
            notification = {
                "type": notification_type,
                "message": message,
                "timestamp": datetime.utcnow().isoformat(),
                "data": data
            }
            for connection in self._active_connections[user_id]:
                await self._send_message(connection, notification)

    async def broadcast(self, message: dict):
        for connection in self._all_connections:
            await self._send_message(connection, message)
