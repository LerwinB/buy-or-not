from fastapi import Depends
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import User, Setting
from app.auth import get_current_user, get_current_admin
from app.config import settings


class TemplatesContext:
    def __init__(self, db: Session, current_user: User = None):
        self.db = db
        self.current_user = current_user

    def common(self):
        return {
            "current_user": self.current_user,
            "app_name": "购物审批委员会",
            "vapid_public_key": settings.VAPID_PUBLIC_KEY,
        }


def get_approval_threshold(db: Session) -> int:
    setting = db.query(Setting).filter(Setting.key == "approval_threshold").first()
    if setting:
        try:
            return int(setting.value)
        except ValueError:
            pass
    return 3


def set_approval_threshold(db: Session, value: int):
    setting = db.query(Setting).filter(Setting.key == "approval_threshold").first()
    if setting:
        setting.value = str(value)
    else:
        setting = Setting(key="approval_threshold", value=str(value))
        db.add(setting)
    db.commit()
