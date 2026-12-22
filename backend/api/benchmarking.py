"""Start benchmark suites and read account-scoped reports."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from benchmarking.datasets import Mode, SUITES
from benchmarking.runs import get_run, list_runs, start_run
from core.security import get_current_user
from models.user import User
from schemas.common import ApiResponse

router = APIRouter(prefix="/benchmarks", tags=["benchmarks"])


class StartBenchmark(BaseModel):
    mode: Mode


@router.get("/suites", response_model=ApiResponse[list[dict]])
async def suites(_: User = Depends(get_current_user)):
    return ApiResponse(code=0, data=[
        {"mode": suite.mode, "version": suite.version, "total": len(suite.cases)}
        for suite in SUITES.values()
    ], message="ok")


@router.post("/runs", status_code=202, response_model=ApiResponse[dict])
async def create_run(body: StartBenchmark, user: User = Depends(get_current_user)):
    run = await start_run(user.id, body.mode)
    if run is None:
        raise HTTPException(status_code=409, detail="已有评测运行中，请稍后再试")
    return ApiResponse(code=0, data=run, message="评测已开始")


@router.get("/runs", response_model=ApiResponse[list[dict]])
async def runs(user: User = Depends(get_current_user)):
    return ApiResponse(code=0, data=await list_runs(user.id), message="ok")


@router.get("/runs/{run_id}", response_model=ApiResponse[dict])
async def run_detail(run_id: str, user: User = Depends(get_current_user)):
    run = await get_run(user.id, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="评测记录不存在")
    return ApiResponse(code=0, data=run, message="ok")
