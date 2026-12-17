from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status

from app.schemas import JobCreateRequest, JobRecord
from app.services.job_manager import (
    JobConflictError,
    JobManager,
    JobNotFoundError,
)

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


@router.post("/{job_id}/cancel", response_model=JobRecord)
def cancel_job(request: Request, job_id: str) -> JobRecord:
    manager: JobManager = request.app.state.job_manager
    try:
        return manager.cancel_job(job_id)
    except JobNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Job not found: {job_id}",
        ) from exc
    except JobConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc


@router.post("/{job_id}/prioritize", response_model=JobRecord)
def prioritize_job(request: Request, job_id: str) -> JobRecord:
    manager: JobManager = request.app.state.job_manager
    try:
        return manager.prioritize_job(job_id)
    except JobNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Job not found: {job_id}",
        ) from exc
    except JobConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc


@router.post("/{job_id}/pause", response_model=JobRecord)
def pause_job(request: Request, job_id: str) -> JobRecord:
    manager: JobManager = request.app.state.job_manager
    try:
        return manager.pause_job(job_id)
    except JobNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Job not found: {job_id}",
        ) from exc
    except JobConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc


@router.post("/{job_id}/resume", response_model=JobRecord)
def resume_job(request: Request, job_id: str) -> JobRecord:
    manager: JobManager = request.app.state.job_manager
    try:
        return manager.resume_job(job_id)
    except JobNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Job not found: {job_id}",
        ) from exc
    except JobConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
