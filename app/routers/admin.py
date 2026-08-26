from fastapi import APIRouter, Request, Depends, Form
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import User, PurchaseRequest, Setting
from app.auth import get_current_admin, get_password_hash
from app.dependencies import get_approval_threshold, set_approval_threshold
from app.services.ai_jury import get_ai_jury_config, save_ai_jury_config
from app.config import settings
from app.services.notifications import get_vapid_public_key

router = APIRouter(prefix="/admin")
templates = Jinja2Templates(directory="app/templates")
templates.env.globals["vapid_public_key"] = get_vapid_public_key


@router.get("/", response_class=HTMLResponse)
def admin_page(
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(get_current_admin),
):
    users = db.query(User).order_by(User.created_at.desc()).all()
    threshold = get_approval_threshold(db)
    return templates.TemplateResponse(
            request,
            "admin.html",
            {
            "current_user": admin,
            "app_name": "购物审批委员会",
            "users": users,
            "threshold": threshold,
        },
    )


@router.post("/users")
def create_user(
    request: Request,
    username: str = Form(...),
    display_name: str = Form(...),
    password: str = Form(...),
    role: str = Form("member"),
    db: Session = Depends(get_db),
    admin: User = Depends(get_current_admin),
):
    if role not in ("member", "admin"):
        role = "member"
    existing = db.query(User).filter(User.username == username).first()
    if existing:
        return templates.TemplateResponse(
            request,
            "admin.html",
            {
                "current_user": admin,
                "app_name": "购物审批委员会",
                "users": db.query(User).order_by(User.created_at.desc()).all(),
                "threshold": get_approval_threshold(db),
                "error": "用户名已存在",
            },
            status_code=400,
        )

    user = User(
        username=username,
        display_name=display_name,
        password_hash=get_password_hash(password),
        role=role,
        is_active=1,
    )
    db.add(user)
    db.commit()
    return RedirectResponse(url="/admin/", status_code=302)


@router.post("/users/{user_id}/toggle")
def toggle_user(
    user_id: str,
    db: Session = Depends(get_db),
    admin: User = Depends(get_current_admin),
):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    if user.id == admin.id:
        raise HTTPException(status_code=400, detail="不能禁用自己")
    user.is_active = 0 if user.is_active else 1
    db.commit()
    return RedirectResponse(url="/admin/", status_code=302)


@router.post("/settings")
def update_settings(
    approval_threshold: int = Form(...),
    db: Session = Depends(get_db),
    admin: User = Depends(get_current_admin),
):
    set_approval_threshold(db, approval_threshold)
    return RedirectResponse(url="/admin/", status_code=302)


@router.get("/ai-jury", response_class=HTMLResponse)
def ai_jury_settings_page(
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(get_current_admin),
):
    config = get_ai_jury_config(db)
    return templates.TemplateResponse(
        request,
        "admin_ai_jury.html",
        {
            "current_user": admin,
            "app_name": "购物审批委员会",
            "config": config,
        },
    )


@router.post("/ai-jury")
def update_ai_jury_settings(
    base_url: str = Form(...),
    api_key: str = Form(""),
    timeout: int = Form(120),
    enabled: str = Form("false"),
    mock_mode: str = Form("false"),
    json_schema_mode: str = Form("false"),
    persona_0: str = Form("finance"),
    display_name_0: str = Form("💰 财务委员"),
    model_name_0: str = Form(""),
    personality_0: str = Form(""),
    persona_1: str = Form("practical"),
    display_name_1: str = Form("🛠️ 实用委员"),
    model_name_1: str = Form(""),
    personality_1: str = Form(""),
    persona_2: str = Form("consumer"),
    display_name_2: str = Form("🔥 消费委员"),
    model_name_2: str = Form(""),
    personality_2: str = Form(""),
    db: Session = Depends(get_db),
    admin: User = Depends(get_current_admin),
):
    config = {
        "base_url": base_url,
        "api_key": api_key,
        "timeout": timeout,
        "enabled": enabled == "on",
        "mock_mode": mock_mode == "on",
        "json_schema_mode": json_schema_mode == "on",
        "jurors": [
            {
                "persona": persona_0,
                "display_name": display_name_0,
                "model_name": model_name_0,
                "personality": personality_0,
            },
            {
                "persona": persona_1,
                "display_name": display_name_1,
                "model_name": model_name_1,
                "personality": personality_1,
            },
            {
                "persona": persona_2,
                "display_name": display_name_2,
                "model_name": model_name_2,
                "personality": personality_2,
            },
        ],
    }
    save_ai_jury_config(db, config)
    return RedirectResponse(url="/admin/ai-jury", status_code=302)
