import dataclasses
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Protocol

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import Engine, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.middleware.trustedhost import TrustedHostMiddleware

from forrt_notify.gating.review_queue import ReviewError, ReviewQueue
from forrt_notify.logging import get_logger
from forrt_notify.models import queries
from forrt_notify.models.db import Document, FindingRow
from forrt_notify.pipeline.problems import DEFAULT_MAX_FILE_MB
from forrt_notify.pipeline.retry import RETRY_STAGES, retry_stage, retryable_problem_ids

GUARD_HEADER = "X-Forrt-Notify"
RUN_IN_PROGRESS = "A pipeline run is in progress"
RETRY_RUNNING = "A retry is already running"


class Process(Protocol):
    def poll(self) -> int | None: ...


class ReviewNote(BaseModel):
    note: str | None = Field(default=None, max_length=500)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _forbidden(detail: str) -> HTTPException:
    return HTTPException(status_code=403, detail=detail)


def _check_same_origin(request: Request) -> None:
    if request.headers.get(GUARD_HEADER) != "1":
        raise _forbidden("Missing request header")
    origin = request.headers.get("origin")
    if origin is not None and origin.split("://", 1)[-1] != request.headers.get("host"):
        raise _forbidden("Cross-origin request")


def create_app(
    engine: Engine,
    *,
    database: str,
    static_dir: Path | None = None,
    clock: Callable[[], datetime] = _utc_now,
    allowed_hosts: list[str] | None = None,
    write_engine: Engine | None = None,
    launcher: Callable[[list[str]], Process] | None = None,
    max_file_mb: int = DEFAULT_MAX_FILE_MB,
) -> FastAPI:
    app = FastAPI(title="FORRT Notify dashboard", docs_url=None, redoc_url=None)
    if allowed_hosts is not None:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)
    actions = write_engine is not None and launcher is not None
    launch_lock = threading.Lock()
    last_launch: list[Process] = []

    @app.exception_handler(SQLAlchemyError)
    async def _db_unavailable(_: Request, exc: SQLAlchemyError) -> JSONResponse:
        get_logger().error("dashboard_error", error_type=type(exc).__name__, exc_info=exc)
        return JSONResponse({"detail": "Database unavailable"}, status_code=503)

    @app.exception_handler(Exception)
    async def _internal_error(_: Request, exc: Exception) -> JSONResponse:
        get_logger().error("dashboard_error", error_type=type(exc).__name__, exc_info=exc)
        return JSONResponse({"detail": "Internal error"}, status_code=500)

    @app.get("/api/summary")
    def summary() -> Any:
        now = clock()
        with Session(engine) as session:
            body = {
                "database": database,
                "documents": queries.document_counts(session),
                "problems": queries.problem_counts(session),
                "problems_by_status": queries.problem_counts_by_status(session),
                "progress": _progress(queries.progress_counts(session, now)),
                "review": dataclasses.asdict(queries.review_queue(session)),
                "lease": _asdict_or_none(queries.active_lease(session, now)),
                "running": _asdict_or_none(queries.current_activity(session, now)),
                "last_runs": [dataclasses.asdict(r) for r in queries.last_runs(session)],
                "actions": actions,
            }
        return jsonable_encoder(body)

    @app.get("/api/papers")
    def papers(
        status: str,
        limit: Annotated[int, Query(ge=1, le=100)] = 10,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> Any:
        with Session(engine) as session:
            page = queries.papers_page(
                session,
                status=status,
                limit=limit,
                offset=offset,
                now=clock(),
                max_file_mb=max_file_mb,
            )
        return jsonable_encoder(dataclasses.asdict(page))

    @app.get("/api/problems")
    def problems(
        stage: str | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 10,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> Any:
        with Session(engine) as session:
            page = queries.problems_page(
                session, stage=stage, limit=limit, offset=offset, max_file_mb=max_file_mb
            )
        return jsonable_encoder(dataclasses.asdict(page))

    @app.get("/api/review")
    def review() -> Any:
        with Session(engine) as session:
            cards = queries.review_cards(session, clock())
        return jsonable_encoder({"items": [dataclasses.asdict(c) for c in cards]})

    writes = APIRouter(dependencies=[Depends(_check_same_origin)])

    def require_actions() -> tuple[Engine, Callable[[list[str]], Process]]:
        if write_engine is None or launcher is None:
            raise _forbidden("Actions are disabled")
        return write_engine, launcher

    def require_idle() -> None:
        if last_launch and last_launch[-1].poll() is None:
            raise HTTPException(status_code=409, detail=RETRY_RUNNING)
        with Session(engine) as session:
            if queries.active_lease(session, clock()) is not None:
                raise HTTPException(status_code=409, detail=RUN_IN_PROGRESS)

    def launch_once(launch: Callable[[list[str]], Process], args: list[str]) -> None:
        last_launch[:] = [launch(args)]

    @writes.post("/api/papers/{source_id}/retry", status_code=202)
    def retry_paper(source_id: str) -> Any:
        _, launch = require_actions()
        with Session(engine) as session:
            status = session.scalar(select(Document.status).where(Document.source_id == source_id))
        if status is None:
            raise HTTPException(status_code=404, detail="Unknown paper")
        stage = retry_stage(status)
        if stage is None:
            raise HTTPException(status_code=422, detail=f"A {status} paper cannot be retried")
        with launch_lock:
            require_idle()
            launch_once(launch, ["retry", f"--paper={source_id}"])
        return {"stage": stage}

    @writes.post("/api/problems/{stage}/retry", status_code=202)
    def retry_problems(stage: str) -> Any:
        _, launch = require_actions()
        if stage not in RETRY_STAGES:
            raise HTTPException(status_code=404, detail="Unknown stage")
        with launch_lock:
            require_idle()
            with Session(engine) as session:
                count = len(retryable_problem_ids(session, stage))
            if count == 0:
                raise HTTPException(status_code=422, detail="No problems at this stage")
            launch_once(launch, ["retry", "--stage", stage])
        return {"count": count}

    def decide(finding_id: int, action: str, body: ReviewNote | None) -> Any:
        write, _ = require_actions()
        try:
            with Session(write) as session, session.begin():
                if session.get(FindingRow, finding_id) is None:
                    raise HTTPException(status_code=404, detail="Unknown finding")
                note = body.note if body else None
                getattr(ReviewQueue(session), action)(finding_id, now=clock(), note=note)
        except ReviewError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"status": "approved" if action == "approve" else "rejected"}

    @writes.post("/api/review/{finding_id}/approve")
    def approve(finding_id: int, body: ReviewNote | None = None) -> Any:
        return decide(finding_id, "approve", body)

    @writes.post("/api/review/{finding_id}/reject")
    def reject(finding_id: int, body: ReviewNote | None = None) -> Any:
        return decide(finding_id, "reject", body)

    app.include_router(writes)

    if static_dir is not None and (static_dir / "index.html").is_file():
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")

    return app


def _progress(progress: queries.Progress) -> dict[str, int]:
    return {**dataclasses.asdict(progress), "completed": progress.completed}


def _asdict_or_none(obj: Any) -> dict[str, Any] | None:
    return None if obj is None else dataclasses.asdict(obj)
