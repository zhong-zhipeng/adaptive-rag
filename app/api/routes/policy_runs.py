"""Opt-in durable policy runs; legacy chat and SSE remain independent."""

from fastapi import APIRouter, Depends, Query, Request

from app.api.dependencies import get_container
from app.core.exceptions import InvalidRequestError
from app.schemas.policy_run import PolicyResumeRequest, PolicyRunRequest, PolicyRunResponse
from app.services.container import AppContainer
from app.services.policy_runs import PolicyRunService

router = APIRouter(prefix="/policy/runs", tags=["policy-runs"])


def get_policy_runs(container: AppContainer = Depends(get_container)) -> PolicyRunService:
    if container.policy_runs is None:
        raise InvalidRequestError("政策检查点功能未启用。")
    return container.policy_runs


@router.post("", response_model=PolicyRunResponse, status_code=202)
async def start_policy_run(
    payload: PolicyRunRequest,
    request: Request,
    service: PolicyRunService = Depends(get_policy_runs),
) -> PolicyRunResponse:
    return await service.submit(payload, trace_id=request.state.trace_id)


@router.get("/{run_id}", response_model=PolicyRunResponse)
async def policy_run_status(
    run_id: str,
    user_id: str = Query(min_length=1, max_length=64),
    service: PolicyRunService = Depends(get_policy_runs),
) -> PolicyRunResponse:
    return await service.status(run_id, user_id)


@router.post("/{run_id}/resume", response_model=PolicyRunResponse)
async def resume_policy_run(
    run_id: str,
    payload: PolicyResumeRequest,
    request: Request,
    service: PolicyRunService = Depends(get_policy_runs),
) -> PolicyRunResponse:
    return await service.resume(run_id, payload.user_id, trace_id=request.state.trace_id)
