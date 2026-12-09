from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status

from app.schemas import JobCreateRequest, JobRecord
from app.services.job_manager import JobManager

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


@router.post("", response_model=JobRecord, status_code=status.HTTP_202_ACCEPTED)
def create_job(request: Request, body: JobCreateRequest) -> JobRecord:
    manager: JobManager = request.app.state.job_manager
    try:
        return manager.submit_job(
            sha256=body.sha256,
            job_type=body.job_type,
            force=body.force,
            options=body.options,
        )
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.get("", response_model=list[JobRecord])
def list_jobs(request: Request) -> list[JobRecord]:
    manager: JobManager = request.app.state.job_manager
    return manager.list_jobs()


@router.get("/{job_id}", response_model=JobRecord)
def get_job(request: Request, job_id: str) -> JobRecord:
    manager: JobManager = request.app.state.job_manager
    record = manager.get_job(job_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Job not found: {job_id}",
        )
    return record
