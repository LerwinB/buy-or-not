from fastapi import APIRouter, Depends, Form, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import User, PurchaseRequest, Comment
from app.auth import get_current_user
from app.services.notifications import dispatch_event, NotificationEvent, EVENT_COMMENT_CREATED

router = APIRouter()


@router.post("/request/{request_id}/comment")
def add_comment(
    request_id: str,
    content: str = Form(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    req = db.query(PurchaseRequest).filter(PurchaseRequest.id == request_id).first()
    if not req:
        raise HTTPException(status_code=404, detail="申请不存在")

    content = content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="评论内容不能为空")

    comment = Comment(request_id=request_id, user_id=user.id, content=content)
    db.add(comment)
    db.commit()

    dispatch_event(
        db,
        NotificationEvent(
            type=EVENT_COMMENT_CREATED,
            request=req,
            actor=user,
        ),
    )

    return RedirectResponse(url=f"/request/{request_id}", status_code=302)
