from sqlalchemy.orm import Session
from app.models import PurchaseRequest, Vote
from app.dependencies import get_approval_threshold


def recalculate_request_status(db: Session, request: PurchaseRequest):
    """根据当前投票和阈值重新计算申请状态。仅对 pending 状态生效。"""
    if request.status not in ("pending",):
        return

    threshold = get_approval_threshold(db)

    approve_count = sum(1 for v in request.votes if v.decision == "approve")
    reject_count = sum(1 for v in request.votes if v.decision == "reject")

    if approve_count >= threshold:
        request.status = "approved"
    elif reject_count >= threshold:
        request.status = "rejected"

    db.commit()
