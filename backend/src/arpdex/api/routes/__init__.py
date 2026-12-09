from .config import router as config_router
from .dashboard import router as dashboard_router
from .papers import router as papers_router
from .trends import router as trends_router

__all__ = ["config_router", "dashboard_router", "papers_router", "trends_router"]
