from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.observability import configure_logging, init_sentry, install_request_logging
from app.core.rate_limit import limiter
from app.services import scheduler as scheduler_module

settings = get_settings()
configure_logging()
init_sentry()

@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Start the background scheduler with the app and stop it cleanly on shutdown."""
    scheduler = None
    if get_settings().scheduler_enabled:
        scheduler_module.STOP.clear()
        scheduler = scheduler_module.build_scheduler(get_settings().scheduler_interval_minutes)
        scheduler.start()  # the first sweep is scheduled a few seconds later, so startup is never blocked
    try:
        yield
    finally:
        if scheduler is not None:
            scheduler_module.STOP.set()  # a sweep in progress stops between users
            scheduler.shutdown(wait=False)


app = FastAPI(title="PaySplit API", lifespan=lifespan)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
install_request_logging(app)
allowed_origins = [settings.frontend_url]
if settings.app_env == "development":
    for dev_origin in (
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5174",
    ):
        if dev_origin not in allowed_origins:
            allowed_origins.append(dev_origin)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(api_router, prefix="/api/v1")
