import uuid
import shutil
from pathlib import Path
from datetime import datetime
from fastapi import APIRouter, Request, Depends, Form, File, UploadFile, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
from PIL import Image
from app.database import get_db
from app.models import User, PurchaseRequest, Vote, Comment, Setting
from app.auth import get_current_user
from app.dependencies import get_approval_threshold
from app.services.approval import recalculate_request_status
from app.services.ai_jury import build_ai_jury_response, decision_icon, decision_label
from app.services.notifications import dispatch_event, NotificationEvent, EVENT_PURCHASE_CREATED, get_vapid_public_key
from app.config import settings

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")
templates.env.globals["vapid_public_key"] = get_vapid_public_key


def status_label(status: str) -> dict:
    mapping = {
        "pending": {"label": "审批中", "emoji": "🟡", "color": "warning"},
        "approved": {"label": "已批准", "emoji": "🟢", "color": "success"},
        "rejected": {"label": "被否决", "emoji": "🔴", "color": "danger"},
        "purchased": {"label": "已购买", "emoji": "📦", "color": "info"},
        "cancelled": {"label": "已撤回", "emoji": "⚪", "color": "secondary"},
    }
    return mapping.get(status, {"label": status, "emoji": "", "color": "light"})


def format_price(price: float) -> str:
    return f"¥{price:,.2f}"


@router.get("/requests", response_class=HTMLResponse)
def index(request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    # 本月统计
    now = datetime.utcnow()
    start_of_month = datetime(now.year, now.month, 1)
    monthly_requests = (
        db.query(PurchaseRequest)
        .filter(PurchaseRequest.created_at >= start_of_month)
        .all()
    )
    total = len(monthly_requests)
    approved = sum(1 for r in monthly_requests if r.status == "approved")
    rejected = sum(1 for r in monthly_requests if r.status == "rejected")
    monthly_total = sum(r.price * r.quantity for r in monthly_requests)

    # 所有申请：pending 在前，然后按创建时间倒序
    all_requests = (
        db.query(PurchaseRequest)
        .order_by(PurchaseRequest.created_at.desc())
        .all()
    )

    # 分组
    pending_requests = [r for r in all_requests if r.status == "pending"]
    finished_requests = [r for r in all_requests if r.status != "pending"]

    # 当前用户投票
    my_votes = {v.request_id: v.decision for v in db.query(Vote).filter(Vote.user_id == user.id).all()}

    # 趣味榜单
    shopper_counts = {}
    for r in monthly_requests:
        shopper_counts[r.user_id] = shopper_counts.get(r.user_id, 0) + 1
    top_shopper = None
    if shopper_counts:
        uid = max(shopper_counts, key=shopper_counts.get)
        u = db.query(User).filter(User.id == uid).first()
        if u:
            top_shopper = {"name": u.display_name, "count": shopper_counts[uid]}

    rejecter_counts = {}
    vote_counts = {}
    all_monthly_votes = db.query(Vote).filter(Vote.created_at >= start_of_month).all()
    for v in all_monthly_votes:
        if v.decision == "reject":
            rejecter_counts[v.user_id] = rejecter_counts.get(v.user_id, 0) + 1
        vote_counts[v.request_id] = vote_counts.get(v.request_id, 0) + 1
    top_rejecter = None
    if rejecter_counts:
        uid = max(rejecter_counts, key=rejecter_counts.get)
        u = db.query(User).filter(User.id == uid).first()
        if u:
            top_rejecter = {"name": u.display_name, "count": rejecter_counts[uid]}

    longest_request = None
    if vote_counts:
        rid = max(vote_counts, key=vote_counts.get)
        r = db.query(PurchaseRequest).filter(PurchaseRequest.id == rid).first()
        if r:
            longest_request = {"title": r.title, "count": vote_counts[rid]}

    return templates.TemplateResponse(
            request,
            "index.html",
            {
            "current_user": user,
            "app_name": "购物审批委员会",
            "pending_requests": pending_requests,
            "finished_requests": finished_requests,
            "my_votes": my_votes,
            "stats": {"total": total, "approved": approved, "rejected": rejected, "monthly_total": monthly_total},
            "leaderboard": {
                "top_shopper": top_shopper,
                "top_rejecter": top_rejecter,
                "longest_request": longest_request,
            },
            "format_price": format_price,
            "status_label": status_label,
        },
    )


@router.get("/request/new", response_class=HTMLResponse)
def new_request_page(request: Request, user: User = Depends(get_current_user)):
    return templates.TemplateResponse(
        request,
        "request_new.html",
        {"current_user": user, "app_name": "购物审批委员会"},
    )


@router.post("/request/new")
def create_request(
    request: Request,
    title: str = Form(...),
    description: str = Form(...),
    price: float = Form(...),
    quantity: int = Form(1),
    product_url: str = Form(None),
    image: UploadFile = File(None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    image_path = None
    if image and image.filename:
        ext = Path(image.filename).suffix.lower()
        if ext not in (".jpg", ".jpeg", ".png", ".webp"):
            return templates.TemplateResponse(
            request,
            "request_new.html",
            {
                    "current_user": user,
                    "app_name": "购物审批委员会",
                    "error": "仅支持 JPG/PNG/WebP 图片",
                },
                status_code=400,
            )

        contents = image.file.read()
        if len(contents) > settings.MAX_IMAGE_SIZE:
            return templates.TemplateResponse(
            request,
            "request_new.html",
            {
                    "current_user": user,
                    "app_name": "购物审批委员会",
                    "error": "图片大小超过 10 MB",
                },
                status_code=400,
            )

        filename = f"{uuid.uuid4().hex}.webp"
        save_dir = settings.UPLOAD_DIR / "products"
        save_path = save_dir / filename

        # 处理图片：缩放 + 转 webp
        from io import BytesIO
        im = Image.open(BytesIO(contents))
        im.thumbnail((1600, 1600), Image.LANCZOS)
        if im.mode in ("RGBA", "P"):
            im = im.convert("RGB")
        im.save(save_path, "WEBP", quality=85)
        image_path = f"/products/{filename}"

    req = PurchaseRequest(
        user_id=user.id,
        title=title,
        description=description,
        price=price,
        quantity=quantity,
        product_url=product_url,
        image_path=image_path,
        status="pending",
    )
    db.add(req)
    db.commit()
    db.refresh(req)

    dispatch_event(
        db,
        NotificationEvent(
            type=EVENT_PURCHASE_CREATED,
            request=req,
            actor=user,
        ),
    )

    return RedirectResponse(url="/requests", status_code=302)


@router.get("/request/{request_id}", response_class=HTMLResponse)
def request_detail(
    request_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    req = db.query(PurchaseRequest).filter(PurchaseRequest.id == request_id).first()
    if not req:
        raise HTTPException(status_code=404, detail="申请不存在")

    my_vote = db.query(Vote).filter(Vote.request_id == request_id, Vote.user_id == user.id).first()

    # 拆分组
    approve_votes = [v for v in req.votes if v.decision == "approve"]
    reject_votes = [v for v in req.votes if v.decision == "reject"]

    # AI 陪审团
    ai_jury = build_ai_jury_response(db, req)

    return templates.TemplateResponse(
            request,
            "request_detail.html",
            {
            "current_user": user,
            "app_name": "购物审批委员会",
            "req": req,
            "my_vote": my_vote.decision if my_vote else None,
            "approve_votes": approve_votes,
            "reject_votes": reject_votes,
            "ai_jury": ai_jury,
            "format_price": format_price,
            "status_label": status_label,
            "decision_icon": decision_icon,
            "decision_label": decision_label,
        },
    )


@router.post("/request/{request_id}/status")
def update_request_status(
    request_id: str,
    status: str = Form(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    req = db.query(PurchaseRequest).filter(PurchaseRequest.id == request_id).first()
    if not req:
        raise HTTPException(status_code=404, detail="申请不存在")

    allowed = {"pending", "approved", "rejected", "purchased", "cancelled"}
    if status not in allowed:
        raise HTTPException(status_code=400, detail="无效状态")

    is_owner = req.user_id == user.id
    is_admin = user.role == "admin"

    # 普通用户只能撤回自己的申请
    if status == "cancelled" and not is_owner and not is_admin:
        raise HTTPException(status_code=403, detail="只能撤回自己的申请")

    # 非 pending 状态修改需要管理员或申请人
    if status != "cancelled" and not is_owner and not is_admin:
        raise HTTPException(status_code=403, detail="无权限修改状态")

    req.status = status
    db.commit()
    return RedirectResponse(url=f"/request/{request_id}", status_code=302)


@router.post("/request/{request_id}/delete")
def delete_request(
    request_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    req = db.query(PurchaseRequest).filter(PurchaseRequest.id == request_id).first()
    if not req:
        raise HTTPException(status_code=404, detail="申请不存在")

    is_owner = req.user_id == user.id
    is_admin = user.role == "admin"

    if not is_owner and not is_admin:
        raise HTTPException(status_code=403, detail="只能删除自己的申请")

    # 删除关联图片
    if req.image_path:
        image_file = settings.UPLOAD_DIR / req.image_path.lstrip("/")
        if image_file.exists():
            image_file.unlink()

    db.delete(req)
    db.commit()
    return RedirectResponse(url="/requests", status_code=302)
