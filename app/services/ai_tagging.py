import asyncio
import json
import logging
import re
from datetime import datetime
from typing import Optional

import httpx
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.database import SessionLocal
from app.models import PurchaseRequest, AITag
from app.schemas import AITagResult
from app.services.ai_jury import (
    call_llm_raw,
    get_ai_jury_config,
    _is_primary_healthy,
    _build_fallback_config,
)

logger = logging.getLogger(__name__)

TAG_CATEGORIES = ["数码", "餐饮", "服饰", "家居", "出行", "学习", "娱乐", "健康", "其他"]
TAG_NECESSITIES = ["必需", "可选", "可提升"]

CATEGORY_META = {
    "数码": {"emoji": "💻", "color": "primary"},
    "餐饮": {"emoji": "🍜", "color": "danger"},
    "服饰": {"emoji": "👕", "color": "warning"},
    "家居": {"emoji": "🛋️", "color": "info"},
    "出行": {"emoji": "🚗", "color": "secondary"},
    "学习": {"emoji": "📚", "color": "success"},
    "娱乐": {"emoji": "🎮", "color": "dark"},
    "健康": {"emoji": "💊", "color": "success"},
    "其他": {"emoji": "📦", "color": "light"},
}

NECESSITY_META = {
    "必需": {"color": "success"},
    "可选": {"color": "warning"},
    "可提升": {"color": "info"},
}

TAG_PROMPT_VERSION = 1
TAG_BATCH_CONCURRENCY = 2
TAG_BACKFILL_MAX_PER_RUN = 30

AI_TAG_SCHEMA = {
    "type": "object",
    "properties": {
        "category": {"type": "string", "enum": TAG_CATEGORIES},
        "necessity": {"type": "string", "enum": TAG_NECESSITIES},
        "keywords": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["category", "necessity", "keywords"],
    "additionalProperties": False,
}

AI_TAG_JSON_SCHEMA_WRAPPER = {
    "name": "ai_tag",
    "strict": True,
    "schema": AI_TAG_SCHEMA,
}

_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def get_tagger_model(config: dict) -> str:
    """审计员模型：配置 tagger_model 优先，否则复用财务委员模型。"""
    if config.get("tagger_model"):
        return config["tagger_model"]
    jurors = config.get("jurors", [])
    finance = next((j for j in jurors if j.get("persona") == "finance"), None)
    selected = finance or (jurors[0] if jurors else {})
    return selected.get("model_name", "")


def build_tag_prompt(request: PurchaseRequest) -> str:
    categories_text = "、".join(TAG_CATEGORIES)
    necessities_text = "、".join(TAG_NECESSITIES)
    return f"""你是购物审批委员会的消费结构审计员。
你只负责为购物申请做消费属性标注，供月度统计使用；不做审批判断，不评价是否值得买。

请为下面的购物申请打三个维度的标签：
1. category（消费分类）：从 {categories_text} 中选一个
2. necessity（必要性）：从 {necessities_text} 中选一个
   - 必需 = 不买会明显影响正常工作生活
   - 可选 = 有现成替代，买了主要提升体验
   - 可提升 = 锦上添花，主要提供情绪价值
3. keywords：2-4 个 2-6 字的短标签，概括这笔消费的特征（如：生产力提升、升级消费、社交需求）

购物申请：
商品名称：{request.title}
价格：{request.price:.2f} 元
数量：{request.quantity}
申请人理由：
{request.description}

请用 JSON 输出，严格遵循以下 schema：
{{
  "category": "{categories_text} 之一",
  "necessity": "{necessities_text} 之一",
  "keywords": ["短标签1", "短标签2"]
}}"""


def _extract_json_object(content: str) -> Optional[dict]:
    """宽容解析模型输出中的 JSON 对象，逐级降级。"""
    if not content:
        return None
    text = content.strip()

    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass

    fence = _CODE_FENCE_RE.search(text)
    if fence:
        try:
            data = json.loads(fence.group(1).strip())
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass

    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            data = json.loads(text[start:end + 1])
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass

    depth = 0
    start_idx = None
    for i, ch in enumerate(text):
        if ch == "{":
            if depth == 0:
                start_idx = i
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and start_idx is not None:
                try:
                    data = json.loads(text[start_idx:i + 1])
                    if isinstance(data, dict):
                        return data
                except json.JSONDecodeError:
                    start_idx = None
    return None


def _normalize_tag(data: dict) -> Optional[AITagResult]:
    """归一化模型输出：越界值兜底，最后过 schema 校验。"""
    if not isinstance(data, dict):
        return None

    raw_category = str(data.get("category") or "").strip()
    if raw_category in TAG_CATEGORIES:
        category = raw_category
    else:
        category = next((c for c in TAG_CATEGORIES if c in raw_category), "其他")

    raw_necessity = str(data.get("necessity") or "").strip()
    if raw_necessity in TAG_NECESSITIES:
        necessity = raw_necessity
    else:
        necessity = next((n for n in TAG_NECESSITIES if n in raw_necessity), "可选")

    keywords = []
    for item in data.get("keywords") or []:
        kw = str(item).strip()[:12]
        if kw and kw not in keywords:
            keywords.append(kw)
        if len(keywords) >= 4:
            break
    if not keywords:
        keywords = [category]

    try:
        return AITagResult(category=category, necessity=necessity, keywords=keywords)
    except Exception:
        return None


def tag_mock(request: PurchaseRequest) -> AITagResult:
    """确定性 mock：同一输入恒等输出，便于测试。"""
    title = request.title or ""
    total = sum(ord(c) for c in title)
    category = TAG_CATEGORIES[total % len(TAG_CATEGORIES)]
    necessity = TAG_NECESSITIES[total % len(TAG_NECESSITIES)]
    keywords = [title[i:i + 3].strip() for i in range(0, min(len(title), 12), 3)]
    keywords = [kw for kw in keywords if kw][:4] or [category]
    return AITagResult(category=category, necessity=necessity, keywords=keywords)


async def generate_tag_result(
    request: PurchaseRequest,
    client: httpx.AsyncClient,
    config: dict,
) -> tuple[Optional[AITagResult], str, Optional[str]]:
    """调用审计员模型生成标签，返回 (result, model_name, error)。不碰数据库。"""
    model_name = get_tagger_model(config)

    if config.get("mock_mode", False):
        return tag_mock(request), model_name, None

    prompt = build_tag_prompt(request)
    content, error = await call_llm_raw(
        client,
        model_name,
        prompt,
        config,
        system_prompt="你是购物审批委员会的消费结构审计员。请严格按用户要求的 JSON schema 输出。",
        schema_wrapper=AI_TAG_JSON_SCHEMA_WRAPPER,
    )
    if error:
        return None, model_name, error

    data = _extract_json_object(content)
    result = _normalize_tag(data) if data else None
    if result is None:
        return None, model_name, "模型返回格式异常"
    return result, model_name, None


def apply_tag(db: Session, request_id: str, result: AITagResult, model_name: str) -> AITag:
    """写入（覆盖）一条标签记录，不提交。"""
    db.query(AITag).filter(AITag.request_id == request_id).delete()
    tag = AITag(
        request_id=request_id,
        category=result.category,
        necessity=result.necessity,
        keywords_json=json.dumps(result.keywords, ensure_ascii=False),
        model_name=model_name,
        prompt_version=TAG_PROMPT_VERSION,
    )
    db.add(tag)
    return tag


async def _resolve_active_config(client: httpx.AsyncClient, config: dict) -> dict:
    """主服务不可用时切换备用 API（每批一次健康检查）。"""
    if config.get("mock_mode", False):
        return config
    if settings.AI_FALLBACK_ENABLED and settings.AI_FALLBACK_BASE_URL and settings.AI_FALLBACK_API_KEY:
        if not await _is_primary_healthy(client, config):
            fallback = _build_fallback_config(config)
            logger.info("主 LLM 服务不可用，打标已切换至备用 API: %s", fallback["base_url"])
            return fallback
    return config


async def tag_single_request(
    db: Session,
    request: PurchaseRequest,
    client: httpx.AsyncClient,
    config: dict,
) -> tuple[Optional[AITag], Optional[str]]:
    """为单笔申请生成标签并写入数据库（不提交）。"""
    result, model_name, error = await generate_tag_result(request, client, config)
    if result is None:
        return None, error
    tag = apply_tag(db, request.id, result, model_name)
    return tag, None


async def tag_requests_batch(db: Session, requests: list, config: dict) -> dict:
    """批量打标：限流并发，统一提交，返回 {success, failed}。"""
    results = {"success": 0, "failed": []}
    if not requests:
        return results

    async with httpx.AsyncClient() as client:
        active_config = await _resolve_active_config(client, config)
        semaphore = asyncio.Semaphore(TAG_BATCH_CONCURRENCY)

        async def _worker(req: PurchaseRequest):
            async with semaphore:
                return req, await tag_single_request(db, req, client, active_config)

        outcomes = await asyncio.gather(*[_worker(r) for r in requests], return_exceptions=True)

    for outcome in outcomes:
        if isinstance(outcome, Exception):
            logger.warning("批量打标单项异常：%s", outcome)
            results["failed"].append({"request_id": None, "title": None, "error": f"调用异常：{type(outcome).__name__}"})
            continue
        req, (tag, error) = outcome
        if tag is not None:
            results["success"] += 1
        else:
            results["failed"].append({"request_id": req.id, "title": req.title, "error": error or "未知错误"})

    db.commit()
    return results


async def run_tagging_for_request(request_id: str) -> None:
    """后台打标任务入口：创建申请后自动生成标签。绝不向外抛异常。

    采用三段式：读取（关会话）→ LLM 调用（不持会话）→ 写入（关会话），
    把 SQLite 持锁时间压到最短。失败静默降级为"未打标"，由审计页补打兜底。
    """
    try:
        db = SessionLocal()
        try:
            req = db.query(PurchaseRequest).filter(PurchaseRequest.id == request_id).first()
            if not req:
                return
            config = get_ai_jury_config(db)
            if not config.get("enabled", True):
                return
        finally:
            db.close()

        async with httpx.AsyncClient() as client:
            active_config = await _resolve_active_config(client, config)
            result, model_name, error = await generate_tag_result(req, client, active_config)

        if result is None:
            logger.warning("后台打标失败（申请 %s）：%s", request_id, error)
            return

        db = SessionLocal()
        try:
            exists = db.query(PurchaseRequest.id).filter(PurchaseRequest.id == request_id).first()
            if not exists:
                return
            apply_tag(db, request_id, result, model_name)
            db.commit()
        finally:
            db.close()
    except Exception:
        logger.warning("后台打标任务异常（申请 %s）", request_id, exc_info=True)


def _month_range(month: str) -> tuple[datetime, datetime]:
    year, mon = month.split("-")
    start = datetime(int(year), int(mon), 1)
    if mon == "12":
        end = datetime(int(year) + 1, 1, 1)
    else:
        end = datetime(int(year), int(mon) + 1, 1)
    return start, end


def get_untagged_requests(db: Session, month: str, limit: int = TAG_BACKFILL_MAX_PER_RUN) -> list:
    """取某月未打标的申请（按创建时间升序，限制单次条数）。"""
    start, end = _month_range(month)
    return (
        db.query(PurchaseRequest)
        .outerjoin(AITag, AITag.request_id == PurchaseRequest.id)
        .filter(
            PurchaseRequest.created_at >= start,
            PurchaseRequest.created_at < end,
            AITag.id.is_(None),
        )
        .order_by(PurchaseRequest.created_at)
        .limit(limit)
        .all()
    )


async def backfill_untagged(db: Session, month: str) -> dict:
    """补打某月未打标申请。"""
    config = get_ai_jury_config(db)
    if not config.get("enabled", True):
        raise ValueError("AI 功能已禁用")
    untagged = get_untagged_requests(db, month)
    if not untagged:
        return {"success": 0, "failed": []}
    return await tag_requests_batch(db, untagged, config)


def compute_spending_structure(db: Session, month: str) -> dict:
    """聚合某月标签，产出消费结构分析数据。金额占比以已打标金额为分母。"""
    start, end = _month_range(month)
    requests = (
        db.query(PurchaseRequest)
        .options(joinedload(PurchaseRequest.ai_tag))
        .filter(
            PurchaseRequest.created_at >= start,
            PurchaseRequest.created_at < end,
        )
        .all()
    )

    total_amount = sum(r.price * r.quantity for r in requests)
    tagged = [r for r in requests if r.ai_tag is not None]
    tagged_amount = sum(r.price * r.quantity for r in tagged)

    def _amount_group(r: PurchaseRequest) -> str:
        if r.status in ("approved", "purchased"):
            return "approved"
        if r.status in ("rejected", "cancelled"):
            return "rejected"
        return "pending"

    top_groups = {"approved": 0.0, "rejected": 0.0, "pending": 0.0}
    for r in requests:
        top_groups[_amount_group(r)] += r.price * r.quantity

    categories = []
    necessity = [{"label": n, "count": 0, "pct": 0.0} for n in TAG_NECESSITIES]
    top_keywords = []

    if tagged:
        by_category = {}
        necessity_counts = {n: 0 for n in TAG_NECESSITIES}
        keyword_counts = {}

        for r in tagged:
            tag = r.ai_tag
            amount = r.price * r.quantity
            entry = by_category.setdefault(
                tag.category,
                {"count": 0, "amount": 0.0, "approved": 0.0, "rejected": 0.0, "pending": 0.0},
            )
            entry["count"] += 1
            entry["amount"] += amount
            entry[_amount_group(r)] += amount
            if tag.necessity in necessity_counts:
                necessity_counts[tag.necessity] += 1
            try:
                keywords = json.loads(tag.keywords_json)
            except json.JSONDecodeError:
                keywords = []
            for kw in keywords:
                keyword_counts[kw] = keyword_counts.get(kw, 0) + 1

        for category, entry in sorted(by_category.items(), key=lambda kv: kv[1]["amount"], reverse=True):
            meta = CATEGORY_META.get(category, CATEGORY_META["其他"])
            categories.append({
                "category": category,
                "emoji": meta["emoji"],
                "color": meta["color"],
                "count": entry["count"],
                "amount": round(entry["amount"], 2),
                "amount_pct": round(entry["amount"] / tagged_amount * 100, 1) if tagged_amount else 0.0,
                "approved_amount": round(entry["approved"], 2),
                "rejected_amount": round(entry["rejected"], 2),
                "pending_amount": round(entry["pending"], 2),
            })

        necessity = [
            {
                "label": n,
                "count": necessity_counts[n],
                "pct": round(necessity_counts[n] / len(tagged) * 100, 1),
            }
            for n in TAG_NECESSITIES
        ]
        top_keywords = [
            {"keyword": kw, "count": c}
            for kw, c in sorted(keyword_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
        ]

    return {
        "month": month,
        "request_count": len(requests),
        "tagged_count": len(tagged),
        "untagged_count": len(requests) - len(tagged),
        "total_amount": round(total_amount, 2),
        "tagged_amount": round(tagged_amount, 2),
        "approved_amount": round(top_groups["approved"], 2),
        "rejected_amount": round(top_groups["rejected"], 2),
        "pending_amount": round(top_groups["pending"], 2),
        "categories": categories,
        "necessity": necessity,
        "top_keywords": top_keywords,
    }


def get_available_months(db: Session) -> list:
    """有申请记录的月份 + 当前月，倒序。"""
    current = datetime.utcnow().strftime("%Y-%m")
    rows = db.query(func.strftime("%Y-%m", PurchaseRequest.created_at)).distinct().all()
    months = {row[0] for row in rows if row[0]}
    months.add(current)
    return sorted(months, reverse=True)


def build_tag_view(tag: Optional[AITag]) -> Optional[dict]:
    """把 AITag 组装为模板可直接渲染的纯 dict。"""
    if tag is None:
        return None
    category_meta = CATEGORY_META.get(tag.category, CATEGORY_META["其他"])
    necessity_meta = NECESSITY_META.get(tag.necessity, {"color": "secondary"})
    try:
        keywords = json.loads(tag.keywords_json)
    except json.JSONDecodeError:
        keywords = []
    return {
        "category": tag.category,
        "category_emoji": category_meta["emoji"],
        "category_color": category_meta["color"],
        "necessity": tag.necessity,
        "necessity_color": necessity_meta["color"],
        "keywords": keywords,
        "model_name": tag.model_name,
    }
