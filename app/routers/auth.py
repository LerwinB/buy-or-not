from fastapi import APIRouter, Request, Depends, Form
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import User
from app.auth import verify_password, create_session, settings as auth_settings
from app.config import settings
from app.services.notifications import get_vapid_public_key

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")
templates.env.globals["vapid_public_key"] = get_vapid_public_key


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return templates.TemplateResponse(request, "login.html", {"error": None})


@router.post("/login")
def login(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.username == username, User.is_active == 1).first()
    if not user or not verify_password(password, user.password_hash):
        return templates.TemplateResponse(
            request,
            "login.html",
            {"error": "用户名或密码错误"},
            status_code=401,
        )

    response = RedirectResponse(url="/requests", status_code=302)
    response.set_cookie(
        key=auth_settings.SESSION_COOKIE_NAME,
        value=create_session(user.id),
        httponly=True,
        max_age=auth_settings.SESSION_MAX_AGE,
        samesite="lax",
    )
    return response


@router.post("/logout")
def logout():
    response = RedirectResponse(url="/login", status_code=302)
    response.delete_cookie(auth_settings.SESSION_COOKIE_NAME)
    return response
