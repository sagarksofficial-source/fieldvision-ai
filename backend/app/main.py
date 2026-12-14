"""FastAPI application. Run:  python -m uvicorn app.main:app --host 127.0.0.1 --port 8000"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from html import escape

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api import analytics, auth, export, live, sessions, sources, system
from app.config import ROOT_DIR, Settings, get_settings
from app.security import RateLimiter, client_address
from app.seo import canonical_site_url

log = logging.getLogger("fieldvision.api")


def check_startup_config(settings: Settings) -> None:
    """User accounts are always required; first-admin creation is a one-time setup route."""
    del settings


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    check_startup_config(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        settings.resolve_dir(settings.upload_dir).mkdir(parents=True, exist_ok=True)
        yield

    app = FastAPI(title="FieldVision AI", version=system.VERSION, lifespan=lifespan)
    app.state.settings = settings
    limiter = RateLimiter(settings.rate_limit_per_minute)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-API-Token"],
    )

    @app.middleware("http")
    async def security_layer(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        path = request.url.path
        if path.startswith("/api/") and path != "/api/health":
            if not limiter.allow(client_address(request, settings.trust_proxy)):
                return JSONResponse({"detail": "Too many requests. Please slow down."}, status_code=429)
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Frame-Options", "DENY")
        # The camera is only allowed for this site itself.
        response.headers.setdefault("Permissions-Policy", "camera=(self), microphone=(), geolocation=()")
        return response

    app.include_router(auth.router)
    app.include_router(analytics.router)
    app.include_router(system.router)
    app.include_router(sources.router)
    app.include_router(sessions.router)
    app.include_router(export.router)
    app.include_router(live.router)

    dist = ROOT_DIR / "frontend" / "dist"
    if settings.serve_frontend and (dist / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        def index_response() -> HTMLResponse:
            page = (dist / "index.html").read_text(encoding="utf-8")
            site_url = canonical_site_url(settings.public_base_url)
            safe_url = escape(site_url, quote=True) if site_url else ""
            canonical = f'<link rel="canonical" href="{safe_url}" />' if safe_url else ""
            social_url = f'<meta property="og:url" content="{safe_url}" />' if safe_url else ""
            page = page.replace("<!-- PUBLIC_CANONICAL -->", canonical)
            page = page.replace("<!-- PUBLIC_OG_URL -->", social_url)
            return HTMLResponse(page)

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa(full_path: str) -> Response:
            if full_path.startswith(("api/", "ws/")):
                raise HTTPException(404, "Not found")
            candidate = (dist / full_path).resolve()
            if full_path and dist.resolve() in candidate.parents and candidate.is_file():
                return FileResponse(candidate)
            return index_response()

    return app


app = create_app()
