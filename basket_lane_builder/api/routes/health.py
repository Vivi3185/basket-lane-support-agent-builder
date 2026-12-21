"""Non-sensitive liveness and injected readiness routes."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response, status

from ..schemas import HealthResponse

router = APIRouter()


@router.get("/live", response_model=HealthResponse)
async def live() -> HealthResponse:
    """Report only that this process can serve HTTP."""

    return HealthResponse(status="live")


@router.get("/ready", response_model=HealthResponse)
async def ready(request: Request, response: Response) -> HealthResponse:
    """Ask the host composition's dependency probe; never expose its details."""

    services = getattr(request.app.state, "services", None)
    if services is None:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return HealthResponse(status="not_ready")
    try:
        result = await services.readiness_probe.is_ready()
    except Exception:
        result = False
    if result is not True:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return HealthResponse(status="not_ready")
    return HealthResponse(status="ready")
