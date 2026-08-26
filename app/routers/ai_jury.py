from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, JSONResponse
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.models import User, PurchaseRequest
from app.services.ai_jury import run_ai_jury, build_ai_jury_response, get_ai_jury_config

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
