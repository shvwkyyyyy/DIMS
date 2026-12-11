import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api import auth, catalog, inventory, locations
from app.config import settings
from app.db.pool import check_db_health
from app.domain.exceptions import DIMSException
from app.domain.schemas import HealthOut

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)

app = FastAPI(
    title="DIMS — Distributed Inventory Management System",
    version="1.0.0",
    description="Distributed inventory API backed by CockroachDB v23.1, HAProxy, and FastAPI.",
)


@app.middleware("http")
async def add_served_by_header(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Served-By"] = settings.pod_name
    return response


@app.exception_handler(DIMSException)
def dims_exception_handler(_: Request, exc: DIMSException) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.get("/health", response_model=HealthOut, tags=["Health"])
def health() -> HealthOut:
    db_info = check_db_health()
    return HealthOut(
        status="ok",
        pod=settings.pod_name,
        db_node_id=db_info["node_id"],
        db_version=db_info["version"],
    )


app.include_router(auth.router)
app.include_router(locations.router)
app.include_router(catalog.router)
app.include_router(inventory.router)
