import dataclasses
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.middleware.trustedhost import TrustedHostMiddleware

from forrt_notify.models import queries


def _utc_now() -> datetime:
    return datetime.now(UTC)


def create_app(
    engine: Engine,
    *,
    database: str,
    static_dir: Path | None = None,
    clock: Callable[[], datetime] = _utc_now,
    allowed_hosts: list[str] | None = None,
) -> FastAPI:
    app = FastAPI(title="FORRT Notify dashboard", docs_url=None, redoc_url=None)
    if allowed_hosts is not None:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)

    @app.exception_handler(SQLAlchemyError)
    async def _db_unavailable(_: Request, __: SQLAlchemyError) -> JSONResponse:
        return JSONResponse({"detail": "Database unavailable"}, status_code=503)

    @app.get("/api/summary")
    def summary() -> Any:
        now = clock()
        with Session(engine) as session:
            body = {
                "database": database,
                "generated_at": now,
                "documents": queries.document_counts(session),
                "findings": [dataclasses.asdict(f) for f in queries.findings_by_module(session)],
                "review": dataclasses.asdict(queries.review_queue(session)),
                "notifications": queries.notification_counts(session),
                "lease": _asdict_or_none(queries.active_lease(session, now)),
            }
        return jsonable_encoder(body)

    @app.get("/api/runs")
    def runs(limit: int = Query(50, ge=1, le=200)) -> Any:
        with Session(engine) as session:
            rows = queries.recent_runs(session, limit)
        return jsonable_encoder({"runs": [dataclasses.asdict(r) for r in rows]})

    @app.get("/api/documents")
    def documents(status: str, limit: int = Query(100, ge=1, le=500)) -> Any:
        with Session(engine) as session:
            rows = queries.documents_by_status(session, status, limit)
        return jsonable_encoder({"documents": [dataclasses.asdict(d) for d in rows]})

    if static_dir is not None and (static_dir / "index.html").is_file():
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")

    return app


def _asdict_or_none(obj: Any) -> dict[str, Any] | None:
    return None if obj is None else dataclasses.asdict(obj)
