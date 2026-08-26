import base64
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from py_vapid import Vapid
from pywebpush import webpush, WebPushException
from sqlalchemy.orm import Session

from app.config import settings
from app.models import User, PurchaseRequest, Vote, Comment, PushSubscription, NotificationPreference

logger = logging.getLogger(__name__)

EVENT_PURCHASE_CREATED = "PURCHASE_CREATED"
EVENT_VOTE_CREATED = "VOTE_CREATED"
EVENT_REQUEST_APPROVED = "REQUEST_APPROVED"
EVENT_REQUEST_REJECTED = "REQUEST_REJECTED"
EVENT_COMMENT_CREATED = "COMMENT_CREATED"
EVENT_AI_REVIEW_COMPLETED = "AI_REVIEW_COMPLETED"


@dataclass
class NotificationEvent:
    type: str
    request: PurchaseRequest
    actor: Optional[User] = None
    extra: Optional[dict] = None


def format_price(price: float) -> str:
    return f"¥{price:,.2f}"


def get_or_create_preferences(db: Session, user_id: str) -> NotificationPreference:
    prefs = db.query(NotificationPreference).filter(NotificationPreference.user_id == user_id).first()
    if not prefs:
        prefs = NotificationPreference(user_id=user_id)
        db.add(prefs)
        db.commit()
        db.refresh(prefs)
    return prefs


def build_message(event: NotificationEvent) -> Optional[dict]:
    """根据事件构造 {title, body, url}，若该事件无需推送则返回 None。"""
    req = event.request
    actor_name = event.actor.display_name if event.actor else "有人"
    url = f"/request/{req.id}"
    price_text = format_price(req.price * req.quantity)

    if event.type == EVENT_PURCHASE_CREATED:
        return {
            "title": "新的购物申请",
            "body": f"{actor_name}申请购买 {req.title} · {price_text}",
            "url": url,
        }

    if event.type == EVENT_VOTE_CREATED:
        decision_text = "批准了" if (event.extra or {}).get("decision") == "approve" else "冷静了一下"
        return {
            "title": "有人审批了你的申请",
            "body": f"{actor_name}{decision_text} {req.title}",
            "url": url,
        }

    if event.type == EVENT_REQUEST_APPROVED:
        return {
            "title": "申请已通过",
            "body": f"{req.title} 已被批准",
            "url": url,
        }

    if event.type == EVENT_REQUEST_REJECTED:
        return {
            "title": "申请被驳回",
            "body": f"{req.title} 已被否决",
            "url": url,
        }

    if event.type == EVENT_COMMENT_CREATED:
        return {
            "title": "新评论",
            "body": f"{actor_name}评论了 {req.title}",
            "url": url,
        }

    if event.type == EVENT_AI_REVIEW_COMPLETED:
        return {
            "title": "AI 陪审团已出结果",
            "body": f"{req.title} 的 AI 评审已完成",
            "url": url,
        }

    return None


def _collect_target_user_ids(db: Session, event: NotificationEvent) -> set[str]:
    """根据事件类型收集目标用户 ID（未过滤偏好）。"""
    req = event.request
    target_ids: set[str] = set()

    if event.type == EVENT_PURCHASE_CREATED:
        # 除申请人外的所有活跃用户
        users = db.query(User).filter(User.is_active == 1, User.id != req.user_id).all()
        target_ids = {u.id for u in users}

    elif event.type in (EVENT_REQUEST_APPROVED, EVENT_REQUEST_REJECTED, EVENT_AI_REVIEW_COMPLETED):
        target_ids = {req.user_id}

    elif event.type == EVENT_VOTE_CREATED:
        # 默认通知申请人，但投票者自己给自己投票时不通知
        actor_id = event.actor.id if event.actor else None
        target_ids = {req.user_id} - {actor_id}
        # 若开启“每次其他人审批动作”，通知其他参与人
        if event.extra and event.extra.get("every_vote_action"):
            voter_ids = {v.user_id for v in req.votes}
            commenter_ids = {c.user_id for c in req.comments}
            participants = voter_ids | commenter_ids
            target_ids |= participants - {actor_id, req.user_id}

    elif event.type == EVENT_COMMENT_CREATED:
        voter_ids = {v.user_id for v in req.votes}
        commenter_ids = {c.user_id for c in req.comments}
        actor_id = event.actor.id if event.actor else None
        target_ids = ({req.user_id} | voter_ids | commenter_ids) - {actor_id}

    return target_ids


def _filter_by_preferences(db: Session, event: NotificationEvent, user_ids: set[str]) -> set[str]:
    """根据用户通知偏好过滤目标用户。"""
    result = set()
    for uid in user_ids:
        prefs = get_or_create_preferences(db, uid)
        if event.type == EVENT_PURCHASE_CREATED and prefs.new_purchase_request:
            result.add(uid)
        elif event.type == EVENT_VOTE_CREATED:
            if uid == event.request.user_id:
                if prefs.my_request_voted:
                    result.add(uid)
            else:
                if prefs.every_vote_action:
                    result.add(uid)
        elif event.type in (EVENT_REQUEST_APPROVED, EVENT_REQUEST_REJECTED) and prefs.my_request_finalized:
            result.add(uid)
        elif event.type == EVENT_COMMENT_CREATED and prefs.new_comment:
            result.add(uid)
        elif event.type == EVENT_AI_REVIEW_COMPLETED and prefs.ai_review_completed:
            result.add(uid)
    return result


def _load_vapid_keys() -> tuple[Optional[str], Optional[str]]:
    private_path = settings.VAPID_PRIVATE_KEY_PATH
    public_path = settings.VAPID_PUBLIC_KEY_PATH
    if not private_path.exists() or not public_path.exists():
        return None, None
    return private_path.read_text().strip(), public_path.read_text().strip()


def _public_key_pem_to_application_server_key(pem_text: str) -> str:
    """将 PEM 格式公钥转换为浏览器 Push API 需要的 base64url 字符串。"""
    public_key = serialization.load_pem_public_key(pem_text.encode("utf-8"))
    if not isinstance(public_key, ec.EllipticCurvePublicKey):
        raise ValueError("VAPID 公钥不是有效的 EC 公钥")
    numbers = public_key.public_numbers()
    x = numbers.x.to_bytes(32, byteorder="big")
    y = numbers.y.to_bytes(32, byteorder="big")
    raw = b"\x04" + x + y
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def get_vapid_public_key() -> str:
    _, public_key_pem = _load_vapid_keys()
    if not public_key_pem:
        return ""
    try:
        return _public_key_pem_to_application_server_key(public_key_pem)
    except Exception as exc:
        logger.warning("VAPID 公钥转换失败: %s", exc)
        return ""


def send_web_push_to_user(db: Session, user_id: str, payload: dict) -> None:
    """向指定用户的所有 Push Subscription 发送 Web Push。"""
    private_path = settings.VAPID_PRIVATE_KEY_PATH
    public_path = settings.VAPID_PUBLIC_KEY_PATH
    if not private_path.exists() or not public_path.exists():
        logger.warning("VAPID 密钥文件未找到，跳过 Web Push 发送")
        return

    subscriptions = db.query(PushSubscription).filter(PushSubscription.user_id == user_id).all()
    if not subscriptions:
        return

    # pywebpush 的 from_string 无法解析带 PEM 头的私钥，直接传 Vapid 实例
    vv = Vapid.from_file(str(private_path))
    data = json.dumps(payload, ensure_ascii=False)

    for sub in subscriptions:
        subscription_info = {
            "endpoint": sub.endpoint,
            "keys": {
                "p256dh": sub.p256dh,
                "auth": sub.auth,
            },
        }
        try:
            webpush(
                subscription_info=subscription_info,
                data=data,
                vapid_private_key=vv,
                vapid_claims={"sub": settings.VAPID_CLAIMS_SUB},
                timeout=10,
            )
            sub.last_used_at = datetime.utcnow()
            db.commit()
        except WebPushException as exc:
            status_code = None
            if exc.response is not None:
                status_code = exc.response.status_code

            # 410 Gone / 404 Not Found 表示订阅已失效
            if status_code in (404, 410):
                logger.info("Push subscription %s 已失效，删除", sub.endpoint[:80])
                db.delete(sub)
                db.commit()
            else:
                logger.warning("Web Push 发送失败 (user=%s, status=%s): %s", user_id, status_code, exc)
        except Exception as exc:
            logger.warning("Web Push 发送异常 (user=%s): %s", user_id, exc)


def dispatch_event(db: Session, event: NotificationEvent) -> None:
    """触发通知事件：计算目标用户 -> 过滤偏好 -> 发送 Web Push。"""
    payload = build_message(event)
    if not payload:
        return

    target_ids = _collect_target_user_ids(db, event)
    if not target_ids:
        return

    target_ids = _filter_by_preferences(db, event, target_ids)
    if not target_ids:
        return

    for user_id in target_ids:
        send_web_push_to_user(db, user_id, payload)
