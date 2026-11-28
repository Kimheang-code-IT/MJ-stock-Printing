from fastapi import APIRouter

from app.api.v1.export import router as export_router
from app.api.v1.search import router as search_router
from app.modules.accounting.router import router as accounting_router
from app.modules.administration.router import router as administration_router
from app.modules.administration.settings_router import router as settings_router
from app.modules.auth.router import router as auth_router
from app.modules.backup.router import router as backup_router
from app.modules.dashboard.router import router as dashboard_router
from app.modules.image.router import router as image_router
from app.modules.pos.router import router as pos_router
from app.modules.reports.router import router as reports_router
from app.modules.setups.router import router as setups_router
from app.modules.stock.router import products_router, router as stock_router

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth_router)
api_router.include_router(setups_router)
api_router.include_router(products_router)
api_router.include_router(stock_router)
api_router.include_router(administration_router)
api_router.include_router(accounting_router)
api_router.include_router(settings_router)
api_router.include_router(backup_router)
api_router.include_router(search_router)
api_router.include_router(pos_router)
api_router.include_router(dashboard_router)
api_router.include_router(reports_router)
api_router.include_router(image_router)
api_router.include_router(export_router)

# Stock & POS module routers are registered; the five setup entities
# (brands, categories, customers, suppliers, uoms) live in setups_router.
