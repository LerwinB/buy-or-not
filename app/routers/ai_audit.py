from datetime import datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.models import User, AIMonthlySummary
from app.services.ai_jury import get_ai_jury_config
from app.services.ai_monthly import compute_monthly_ai_stats
from app.services.ai_tagging import (
    backfill_untagged,
    compute_spending_structure,
    get_available_months,
    get_untagged_requests,
)
from app.services.notifications import get_vapid_public_key

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")
templates.env.globals["vapid_public_key"] = get_vapid_public_key


def _valid_month(month: str = None) -> str:
    if month:
        try:
            datetime.strptime(month, "%Y-%m")
            return month
        except ValueError:
            pass
    return datetime.utcnow().strftime("%Y-%m")


@router.get("/ai-audit", response_class=HTMLResponse)
def ai_audit_page(
    request: Request,
    month: str = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    month = _valid_month(month)
    config = get_ai_jury_config(db)

    structure = compute_spending_structure(db, month)
    ai_stats = compute_monthly_ai_stats(db, month)
    summary = db.query(AIMonthlySummary).filter(AIMonthlySummary.month == month).first()
    untagged = get_untagged_requests(db, month)

    return templates.TemplateResponse(
        request,
        "ai_audit.html",
        {
            "current_user": user,
            "app_name": "购物审批委员会",
            "month": month,
            "months": get_available_months(db),
            "structure": structure,
            "ai_stats": ai_stats,
            "summary": summary,
            "untagged": untagged,
            "ai_enabled": config.get("enabled", True),
        },
    )


@router.post("/api/ai/tags/backfill")
async def backfill_tags(
    month: str = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    month = _valid_month(month)
    try:
        result = await backfill_untagged(db, month)
    except ValueError as e:
        return JSONResponse(status_code=403, content={"detail": str(e)})
    return JSONResponse(content=result)
