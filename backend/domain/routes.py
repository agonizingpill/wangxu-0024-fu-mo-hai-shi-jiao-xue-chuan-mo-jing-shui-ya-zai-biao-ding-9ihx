"""Mount equipment, trial scheduling and teaching pool permits."""
from fastapi import APIRouter

from domain import asset_routes, basin_routes, fit_routes, permit_routes

router = APIRouter()
for member in (asset_routes.router, basin_routes.router, fit_routes.router, permit_routes.router):
    router.include_router(member)
