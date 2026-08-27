from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.responses import FileResponse, RedirectResponse
from app.database import engine, Base
from app.models import User, Setting
from app.routers import auth, requests, votes, comments, admin, ai_jury, notifications, ai_audit
from app.config import settings
from app.dependencies import set_approval_threshold
from sqlalchemy.orm import Session
from app.database import SessionLocal


def init_db():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        # 初始化审批阈值
        setting = db.query(Setting).filter(Setting.key == "approval_threshold").first()
        if not setting:
            set_approval_threshold(db, settings.APPROVAL_THRESHOLD)
    finally:
        db.close()


app = FastAPI(title=settings.APP_NAME)
app.mount("/uploads", StaticFiles(directory=str(settings.UPLOAD_DIR)), name="uploads")
app.mount("/static", StaticFiles(directory="app/static"), name="static")

templates = Jinja2Templates(directory="app/templates")

app.include_router(auth.router)
app.include_router(requests.router)
app.include_router(votes.router)
app.include_router(comments.router)
app.include_router(admin.router)
app.include_router(ai_jury.router)
app.include_router(ai_audit.router)
app.include_router(notifications.router)


@app.get("/")
def root():
    return RedirectResponse(url="/requests")


@app.get("/service-worker.js")
def service_worker():
    """从 /static/service-worker.js 读取内容并以 JS 类型返回，scope 为 /。"""
    sw_path = Path(__file__).resolve().parent / "static" / "service-worker.js"
    if not sw_path.exists():
        return RedirectResponse(url="/static/service-worker.js")
    return FileResponse(str(sw_path), media_type="application/javascript")


@app.exception_handler(401)
def unauthorized_handler(request: Request, exc):
    return RedirectResponse(url="/login", status_code=302)


init_db()
