from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.config import settings
from app.database import get_db
from app.models import User, PushSubscription, NotificationPreference
from app.schemas import PushSubscriptionCreate, NotificationPreferencesUpdate
from app.services.notifications import get_or_create_preferences, get_vapid_public_key

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")
templates.env.globals["vapid_public_key"] = get_vapid_public_key


@router.get("/api/notifications/vapid-public-key")
def vapid_public_key(user: User = Depends(get_current_user)):
    return JSONResponse(content={"public_key": get_vapid_public_key()})


@router.post("/api/notifications/subscribe")
def subscribe(
    payload: PushSubscriptionCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    existing = (
        db.query(PushSubscription)
        .filter(PushSubscription.endpoint == payload.endpoint)
        .first()
    )
    if existing:
        existing.user_id = user.id
        existing.p256dh = payload.p256dh
        existing.auth = payload.auth
        existing.device_name = payload.device_name
    else:
        sub = PushSubscription(
            user_id=user.id,
            endpoint=payload.endpoint,
            p256dh=payload.p256dh,
            auth=payload.auth,
            device_name=payload.device_name,
        )
        db.add(sub)
    db.commit()
    return JSONResponse(content={"ok": True})


@router.post("/api/notifications/unsubscribe")
def unsubscribe(
    endpoint: str = Form(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    sub = (
        db.query(PushSubscription)
        .filter(PushSubscription.endpoint == endpoint, PushSubscription.user_id == user.id)
        .first()
    )
    if sub:
        db.delete(sub)
        db.commit()
    return JSONResponse(content={"ok": True})


@router.get("/api/notifications/preferences")
def get_preferences(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    prefs = get_or_create_preferences(db, user.id)
    return JSONResponse(content={
        "new_purchase_request": prefs.new_purchase_request,
        "my_request_voted": prefs.my_request_voted,
        "my_request_finalized": prefs.my_request_finalized,
        "new_comment": prefs.new_comment,
        "ai_review_completed": prefs.ai_review_completed,
        "every_vote_action": prefs.every_vote_action,
    })


@router.post("/api/notifications/preferences")
def update_preferences(
    request: Request,
    new_purchase_request: bool = Form(True),
    my_request_voted: bool = Form(True),
    my_request_finalized: bool = Form(True),
    new_comment: bool = Form(True),
    ai_review_completed: bool = Form(True),
    every_vote_action: bool = Form(False),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    prefs = get_or_create_preferences(db, user.id)
    prefs.new_purchase_request = new_purchase_request
    prefs.my_request_voted = my_request_voted
    prefs.my_request_finalized = my_request_finalized
    prefs.new_comment = new_comment
    prefs.ai_review_completed = ai_review_completed
    prefs.every_vote_action = every_vote_action
    db.commit()

    if request.headers.get("accept") == "application/json":
        return JSONResponse(content={"ok": True})
    return RedirectResponse(url="/notifications/settings", status_code=302)


@router.get("/notifications/settings", response_class=HTMLResponse)
def notification_settings_page(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    prefs = get_or_create_preferences(db, user.id)
    return templates.TemplateResponse(
        request,
        "notifications_settings.html",
        {
            "current_user": user,
            "app_name": settings.APP_NAME,
            "prefs": prefs,
        },
    )
