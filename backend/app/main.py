import logging
from time import perf_counter
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.config import get_settings
from app.database import SessionLocal, init_db
from app.routers import (
    wing,
    assets,
    asset_batches,
    health_center,
    auth,
    catalog,
    consistency,
    credentials,
    external_nodes,
    instances,
    integrations,
    logs,
    komari,
    panel_inventory,
    program_inventory,
    metrics,
    resources,
    organization,
    sni,
    startup_script,
    saved_scripts,
    users,
    terminal,
    tasks,
    maintenance,
    migration_drills,
    server_ops,
)
from app.seed import seed_admin
from app.services.task_queue import TaskWorker
from app.services.collector import start_scheduler, stop_scheduler

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
# AsyncSSH INFO includes full commands and can expose installation tokens.
logging.getLogger("asyncssh").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    db = SessionLocal()
    try:
        seed_admin(db)
    finally:
        db.close()
    scheduler = start_scheduler()
    if wing.TOKEN:
        from datetime import datetime, timedelta
        scheduler.add_job(wing.sync, 'interval', seconds=60, id='ctyun_asset_sync', max_instances=1,
                          coalesce=True, next_run_time=datetime.now()+timedelta(seconds=8))
    scheduler.add_job(health_center.evaluate_scheduled, 'interval', minutes=5, id='health_rules',
                      replace_existing=True, coalesce=True, max_instances=1)
    logger.info("Lightsail Manager API 已启动")
    settings = get_settings()
    worker = TaskWorker(SessionLocal, tasks.execute_job, settings.task_parallelism)
    if settings.task_worker_enabled:
        worker.start()
    try:
        yield
    finally:
        worker.stop()
        stop_scheduler()
    logger.info("Lightsail Manager API 已停止")


app = FastAPI(title="Lightsail Manager", version="1.0.0", lifespan=lifespan)

settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def log_slow_requests(request: Request, call_next):
    started = perf_counter()
    response = await call_next(request)
    duration = perf_counter() - started
    response.headers["Server-Timing"] = f"app;dur={duration * 1000:.1f}"
    if duration >= 1:
        logger.info(
            "慢请求 %s %s status=%s duration=%.2fs",
            request.method,
            request.url.path,
            response.status_code,
            duration,
        )
    return response

app.include_router(wing.router, prefix="/api")
app.include_router(auth.router, prefix="/api")
app.include_router(assets.router, prefix="/api")
app.include_router(asset_batches.router, prefix="/api")
app.include_router(health_center.router, prefix="/api")
app.include_router(tasks.router, prefix="/api")
app.include_router(maintenance.router, prefix="/api")
app.include_router(migration_drills.router, prefix="/api")
app.include_router(komari.router, prefix="/api")
app.include_router(panel_inventory.router, prefix="/api")
app.include_router(program_inventory.router, prefix="/api")
app.include_router(users.router, prefix="/api")
app.include_router(credentials.router, prefix="/api")
app.include_router(catalog.router, prefix="/api")
app.include_router(resources.router, prefix="/api")
app.include_router(organization.router, prefix="/api")
app.include_router(instances.router, prefix="/api")
app.include_router(terminal.router, prefix="/api")
app.include_router(server_ops.router, prefix="/api")
app.include_router(external_nodes.router, prefix="/api")
app.include_router(integrations.router, prefix="/api")
app.include_router(metrics.router, prefix="/api")
app.include_router(logs.router, prefix="/api")
app.include_router(sni.router, prefix="/api")
app.include_router(consistency.router, prefix="/api")
app.include_router(startup_script.router, prefix="/api")
app.include_router(saved_scripts.router, prefix="/api")


@app.get("/api/health")
def health() -> dict:
    db = SessionLocal()
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001
        logger.exception("健康检查数据库失败")
        raise HTTPException(status_code=503, detail="database unavailable") from exc
    finally:
        db.close()
    return {"status": "ok", "database": "ok"}
