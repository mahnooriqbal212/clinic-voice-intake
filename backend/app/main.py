"""Entry point of the backend API."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse

from app.config import get_settings
from app.db.errors import register_database_error_handler
from app.db.redis import close_redis, register_redis_error_handler
from app.db.session import close_engine
from app.errors import register_error_handlers
from app.routers import admin, auth, doctor, health, patient, reception
from app.security.client_address import TrustedProxyClientMiddleware
from app.security.patient_access import INTAKE_TOKEN_HEADER

# Load settings now, so a missing one stops the app at startup and not in the middle of a request
settings = get_settings()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    """Run code at startup (before yield) and at shutdown (after yield)."""
    yield
    await close_engine()
    await close_redis()


# docs_url=None turns off the default light docs page, so we can serve a dark one below
app = FastAPI(title="Clinic Voice Intake API", docs_url=None, lifespan=lifespan)
register_error_handlers(app)
register_database_error_handler(app)
register_redis_error_handler(app)

# Only the clinic frontend may call this API from a browser
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type", INTAKE_TOKEN_HEADER],
)

# Per-IP limits must see the address our hosting proxy wrote, not one the caller made up
app.add_middleware(TrustedProxyClientMiddleware, proxy_count=settings.trusted_proxy_count)

app.include_router(health.router)
app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(reception.router)
app.include_router(doctor.router)
app.include_router(patient.router)


@app.get("/docs", include_in_schema=False)
def show_dark_docs() -> HTMLResponse:
    """Show the API docs page using Swagger UI's built-in dark theme."""
    page = get_swagger_ui_html(openapi_url=app.openapi_url, title=app.title)
    dark_html = page.body.decode().replace("<html>", '<html class="dark-mode">', 1)
    return HTMLResponse(dark_html)
