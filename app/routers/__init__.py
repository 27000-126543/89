from app.routers.auth import router as auth_router
from app.routers.users import router as users_router
from app.routers.departments import router as departments_router
from app.routers.repairs import router as repairs_router
from app.routers.cleaning import router as cleaning_router
from app.routers.linen import router as linen_router
from app.routers.meals import router as meals_router
from app.routers.waste import router as waste_router
from app.routers.security import router as security_router
from app.routers.reports import router as reports_router
from app.routers.alerts import router as alerts_router
from app.routers.websocket import router as websocket_router

__all__ = [
    "auth_router",
    "users_router",
    "departments_router",
    "repairs_router",
    "cleaning_router",
    "linen_router",
    "meals_router",
    "waste_router",
    "security_router",
    "reports_router",
    "alerts_router",
    "websocket_router"
]
