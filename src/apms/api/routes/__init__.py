"""FastAPI router aggregation for health, portfolios, simulations, approvals, and audit."""

from apms.api.routes.approvals import router as approvals_router
from apms.api.routes.audit import router as audit_router
from apms.api.routes.health import router as health_router
from apms.api.routes.overview import router as overview_router
from apms.api.routes.portfolios import router as portfolios_router
from apms.api.routes.simulations import router as simulations_router

__all__ = [
    "approvals_router",
    "audit_router",
    "health_router",
    "overview_router",
    "portfolios_router",
    "simulations_router",
]
