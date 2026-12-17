from fastapi import APIRouter

from app.api.endpoints.health import router as health_router
from app.api.endpoints.media import router as media_router
from app.api.endpoints.tasks import router as tasks_router

router = APIRouter()

router.include_router(health_router)
router.include_router(tasks_router)
router.include_router(media_router)
