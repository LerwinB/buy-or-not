from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Form
from fastapi.responses import RedirectResponse, JSONResponse
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.models import User, PurchaseRequest, AIMonthlySummary
from app.services.ai_jury import run_ai_jury, build_ai_jury_response, get_ai_jury_config
from app.services.ai_monthly import compute_monthly_ai_stats, generate_monthly_summary

router = APIRouter()


@router.post("/request/{request_id}/ai-jury")
async def summon_ai_jury(
    request_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    config = get_ai_jury_config(db)
    if not config.get("enabled", True):
        raise HTTPException(status_code=403, detail="AI 陪审团功能已禁用")

    req = db.query(PurchaseRequest).filter(PurchaseRequest.id == request_id).first()
    if not req:
        raise HTTPException(status_code=404, detail="申请不存在")

    await run_ai_jury(db, req)
    return RedirectResponse(url=f"/request/{request_id}", status_code=302)


@router.get("/api/request/{request_id}/ai-jury")
def get_ai_jury_status(
    request_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    req = db.query(PurchaseRequest).filter(PurchaseRequest.id == request_id).first()
    if not req:
        raise HTTPException(status_code=404, detail="申请不存在")

    data = build_ai_jury_response(db, req)
    return JSONResponse(content=data.model_dump())


@router.get("/api/ai/monthly-summary")
def get_monthly_summary(
    month: str = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    stats = compute_monthly_ai_stats(db, month)
    stored = db.query(AIMonthlySummary).filter(AIMonthlySummary.month == stats.month).first()

    summary_data = None
    if stored:
        summary_data = {
            "month": stored.month,
            "has_summary": True,
            "comment": stored.comment,
            "model_name": stored.model_name,
            "generated_at": stored.updated_at.isoformat() if stored.updated_at else None,
        }
    else:
        summary_data = {
            "month": stats.month,
            "has_summary": False,
            "comment": None,
            "model_name": None,
            "generated_at": None,
        }

    return JSONResponse(content={
        "stats": stats.model_dump(),
        "summary": summary_data,
    })


@router.post("/api/ai/monthly-summary/generate")
async def generate_monthly_summary_route(
    month: str = Form(None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    target_month = None
    if month:
        try:
            datetime.strptime(month, "%Y-%m")
            target_month = month
        except ValueError:
            target_month = None

    try:
        summary = await generate_monthly_summary(db, user.id, target_month)
    except ValueError as e:
        error_msg = str(e)
        if "禁用" in error_msg:
            raise HTTPException(status_code=403, detail=error_msg)
        elif "暂无" in error_msg or "未配置" in error_msg:
            raise HTTPException(status_code=400, detail=error_msg)
        else:
            raise HTTPException(status_code=502, detail=error_msg)

    return JSONResponse(content={
        "month": summary.month,
        "has_summary": True,
        "comment": summary.comment,
        "model_name": summary.model_name,
        "generated_at": summary.updated_at.isoformat() if summary.updated_at else None,
    })
