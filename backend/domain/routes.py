"""Compose workshop, bench prediction, batch and actual release APIs."""
from fastapi import APIRouter
from domain import batch_routes, inventory_routes, model_routes, order_routes, tune_routes

router=APIRouter()
for group in (inventory_routes,model_routes,order_routes,tune_routes,batch_routes):
    router.include_router(group.router)
