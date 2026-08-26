from fastapi import APIRouter, Depends, Form, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import User, PurchaseRequest, Vote
from app.auth import get_current_user
from app.services.approval import recalculate_request_status
from app.services.notifications import (
    dispatch_event,
    NotificationEvent,
    EVENT_VOTE_CREATED,
    EVENT_REQUEST_APPROVED,
    EVENT_REQUEST_REJECTED,
)

router = APIRouter()


@router.post("/request/{request_id}/vote")
def vote(
    request_id: str,
    decision: str = Form(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    req = db.query(PurchaseRequest).filter(PurchaseRequest.id == request_id).first()
    if not req:
        raise HTTPException(status_code=404, detail="申请不存在")
    if req.status != "pending":
        raise HTTPException(status_code=400, detail="该申请已结束审批")
    if decision not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="无效投票")

    existing = db.query(Vote).filter(Vote.request_id == request_id, Vote.user_id == user.id).first()
    is_withdraw = False
    if existing:
        if existing.decision == decision:
            # 重复点击则撤回
            db.delete(existing)
            is_withdraw = True
        else:
            existing.decision = decision
    else:
        db.add(Vote(request_id=request_id, user_id=user.id, decision=decision))

    db.commit()
    db.refresh(req)

    previous_status = req.status
    recalculate_request_status(db, req)
    db.refresh(req)

    # 投票动作通知（撤回时不通知）
    if not is_withdraw:
        dispatch_event(
            db,
            NotificationEvent(
                type=EVENT_VOTE_CREATED,
                request=req,
                actor=user,
                extra={"decision": decision},
            ),
        )

    # 状态发生最终变化时通知申请人
    if previous_status == "pending" and req.status == "approved":
        dispatch_event(
            db,
            NotificationEvent(
                type=EVENT_REQUEST_APPROVED,
                request=req,
                actor=user,
            ),
        )
    elif previous_status == "pending" and req.status == "rejected":
        dispatch_event(
            db,
            NotificationEvent(
                type=EVENT_REQUEST_REJECTED,
                request=req,
                actor=user,
            ),
        )

    return RedirectResponse(url=f"/request/{request_id}", status_code=302)
