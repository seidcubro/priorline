"""Central API router composition.

This module is responsible for mounting individual route modules on the main app
router and providing a single import point for `FastAPI.include_router(...)`.
"""

from fastapi import APIRouter

from .edges import router as edges_router
from .jobs import router as jobs_router
from .players import router as players_router
from .record import router as record_router
from .marketing import router as marketing_router
from .visits import router as visits_router

router = APIRouter(prefix="/api/v1", tags=["v1"])

router.include_router(players_router)
router.include_router(jobs_router)
router.include_router(edges_router)
router.include_router(record_router)
router.include_router(visits_router)
router.include_router(marketing_router)
