from fastapi import APIRouter

from app.api.v1.account import router as account_router
from app.api.v1.admin import router as admin_router
from app.api.v1.admin_ops import router as admin_ops_router
from app.api.v1.allocation import router as allocation_router
from app.api.v1.auth import profile_router, router as auth_router
from app.api.v1.health import router as health_router
from app.api.v1.ledger import router as ledger_router
from app.api.v1.kyc import router as kyc_router
from app.api.v1.public import router as public_router
from app.api.v1.rules import router as rules_router
from app.api.v1.notifications import router as notifications_router
from app.api.v1.transactions import router as transactions_router
from app.api.v1.webhooks import router as webhooks_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(auth_router)
api_router.include_router(profile_router)
api_router.include_router(kyc_router)
api_router.include_router(webhooks_router)

api_router.include_router(ledger_router)
api_router.include_router(admin_router)
api_router.include_router(admin_ops_router)
api_router.include_router(account_router)
api_router.include_router(public_router)
api_router.include_router(rules_router)
api_router.include_router(allocation_router)
api_router.include_router(transactions_router)
api_router.include_router(notifications_router)
