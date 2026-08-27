import asyncio
import json
import logging
from typing import Optional

import httpx
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

from app.config import settings
from app.models import PurchaseRequest, AIReview, Setting
from app.schemas import AIReviewResult, AIJurySummary, AIJuryStatusResponse, AIReviewResponse
from app.services.notifications import dispatch_event, NotificationEvent, EVENT_AI_REVIEW_COMPLETED

AI_REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "decision": {"type": "string", "enum": ["approve", "consider", "reject"]},
        "score": {"type": "integer", "minimum": 0, "maximum": 100},
        "reason": {"type": "string"},
        "comment": {"type": "string"},
    },
    "required": ["decision", "score", "reason", "comment"],
    "additionalProperties": False,
}

AI_REVIEW_JSON_SCHEMA_WRAPPER = {
    "name": "ai_review",
    "strict": True,
    "schema": AI_REVIEW_SCHEMA,
}


AI_JURY_CONFIG_KEY = "ai_jury_config"


def get_default_ai_jury_config() -> dict:
    """从 .env / 环境变量获取默认 AI 陪审团配置。"""
    return {
        "base_url": settings.AI_BASE_URL,
        "api_key": settings.AI_API_KEY,
        "timeout": settings.AI_TIMEOUT,
        "enabled": settings.AI_JURY_ENABLED,
        "mock_mode": settings.AI_MOCK_MODE,
        "json_schema_mode": settings.AI_JSON_SCHEMA_MODE,
        "jurors": get_ai_jurors_from_env(),
    }


def get_ai_jurors_from_env() -> list:
    """从 AI_JURORS 环境变量解析委员配置。"""
    from app.config import parse_ai_jurors
    return parse_ai_jurors(settings.AI_JURORS)


def get_ai_jury_config(db: Optional[Session] = None) -> dict:
    """读取 AI 陪审团配置，数据库配置优先于 .env 默认值。"""
    defaults = get_default_ai_jury_config()
    if db is None:
        return defaults
    setting = db.query(Setting).filter(Setting.key == AI_JURY_CONFIG_KEY).first()
    if not setting or not setting.value:
        return defaults
    try:
        stored = json.loads(setting.value)
    except json.JSONDecodeError:
        return defaults

    # 合并：数据库值覆盖默认值
    config = defaults.copy()
    for key in ("base_url", "api_key", "timeout", "enabled", "mock_mode", "json_schema_mode"):
        if key in stored:
            config[key] = stored[key]
    if "jurors" in stored and isinstance(stored["jurors"], list) and stored["jurors"]:
        config["jurors"] = stored["jurors"]
    return config


def save_ai_jury_config(db: Session, config: dict):
    """保存 AI 陪审团配置到数据库。"""
    value = json.dumps(config, ensure_ascii=False)
    setting = db.query(Setting).filter(Setting.key == AI_JURY_CONFIG_KEY).first()
    if setting:
        setting.value = value
    else:
        setting = Setting(key=AI_JURY_CONFIG_KEY, value=value)
        db.add(setting)
    db.commit()


def get_ai_jurors(db: Optional[Session] = None) -> list:
    """返回当前生效的 AI 委员配置列表。"""
    return get_ai_jury_config(db).get("jurors", [])


async def _is_primary_healthy(client: httpx.AsyncClient, config: dict) -> bool:
    """快速检查主 LLM 服务是否可达。"""
    base_url = config.get("base_url", "").rstrip("/")
    if not base_url:
        return False
    # Ollama 用 /api/tags，OpenAI-compatible 用 /models
    for path in ("/models", "/api/tags"):
        try:
            resp = await client.get(base_url + path, timeout=3)
            # 任意小于 500 的响应都认为服务在线
            if resp.status_code < 500:
                return True
        except Exception:
            continue
    return False


def _build_fallback_config(config: dict) -> dict:
    """构造备用 API 配置。"""
    fallback = config.copy()
    fallback["base_url"] = settings.AI_FALLBACK_BASE_URL
    fallback["api_key"] = settings.AI_FALLBACK_API_KEY
    fallback["timeout"] = settings.AI_FALLBACK_TIMEOUT
    fallback["json_schema_mode"] = settings.AI_FALLBACK_JSON_SCHEMA_MODE
    # 如果指定了备用模型，覆盖所有委员的模型名
    fallback_model = settings.AI_FALLBACK_MODEL
    if fallback_model:
        fallback["jurors"] = [
            {**j, "model_name": fallback_model} for j in fallback.get("jurors", [])
        ]
    return fallback


def build_prompt(request: PurchaseRequest, juror: dict) -> str:
    return f"""你是一个私人购物审批委员会的AI成员。

这个系统主要用于朋友之间的购物审批和娱乐。你的意见仅供参考，不影响真实审批结果。

你当前的角色是：{juror['display_name']}。
你的性格是：{juror['personality']}。

请从以下因素判断：
1. 商品是否有明确用途
2. 价格与用途是否匹配
3. 是否存在明显重复购买
4. 申请理由是否充分
5. 是否属于典型冲动消费

购物申请：
商品名称：{request.title}
价格：{request.price:.2f} 元
数量：{request.quantity}
申请人理由：
{request.description}

请用 JSON 输出，严格遵循以下 schema：
{{
  "decision": "approve" | "consider" | "reject",
  "score": 0-100 的整数,
  "reason": "不超过100字的审批理由",
  "comment": "一句有趣的委员会评语"
}}
"""


def _parse_review_json(content: str) -> Optional[AIReviewResult]:
    """解析并校验模型返回的 JSON。"""
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        return None

    try:
        return AIReviewResult(**data)
    except Exception:
        return None


async def call_llm_raw(
    client: httpx.AsyncClient,
    model_name: str,
    prompt: str,
    config: dict,
    system_prompt: str = "你是一个购物审批委员会的 AI 成员。请严格按用户要求的 JSON schema 输出。",
    schema_wrapper: Optional[dict] = None,
) -> tuple[Optional[str], Optional[str]]:
    """调用 OpenAI-compatible 接口，返回 (raw_content, error)。
    schema_wrapper 为 dict 时用于 json_schema 模式，为 None 时用 json_object 模式。
    """
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": prompt},
    ]

    use_json_schema = config.get("json_schema_mode", True) and schema_wrapper is not None
    if use_json_schema:
        response_format = {
            "type": "json_schema",
            "json_schema": schema_wrapper,
        }
    else:
        response_format = {"type": "json_object"}

    payload = {
        "model": model_name,
        "messages": messages,
        "stream": False,
        "response_format": response_format,
    }

    headers = {"Content-Type": "application/json"}
    api_key = config.get("api_key", "")
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    try:
        resp = await client.post(
            f"{config.get('base_url', '').rstrip('/')}/chat/completions",
            json=payload,
            headers=headers,
            timeout=config.get("timeout", 120),
        )
    except httpx.ConnectError:
        return None, "无法连接 LLM 服务，请检查 AI_BASE_URL"
    except httpx.TimeoutException:
        return None, "LLM 服务响应超时"
    except Exception as e:
        return None, f"请求异常：{type(e).__name__}"

    if resp.status_code == 401 or resp.status_code == 403:
        return None, "API Key 无效或权限不足"
    if resp.status_code == 404:
        return None, f"模型未找到：{model_name}"
    if resp.status_code >= 500:
        return None, f"LLM 服务错误：HTTP {resp.status_code}"
    if resp.status_code != 200:
        return None, f"LLM 请求失败：HTTP {resp.status_code}"

    try:
        body = resp.json()
    except json.JSONDecodeError:
        return None, "LLM 返回非 JSON 响应"

    choices = body.get("choices") or []
    if not choices:
        return None, "LLM 返回结果为空"

    content = choices[0].get("message", {}).get("content", "")
    if not content:
        return None, "LLM 返回内容为空"

    return content, None


async def _call_llm(
    client: httpx.AsyncClient,
    model_name: str,
    prompt: str,
    config: dict,
) -> tuple[Optional[AIReviewResult], Optional[str]]:
    """调用 OpenAI-compatible 接口，返回 (result, error)。"""
    content, error = await call_llm_raw(
        client, model_name, prompt, config,
        schema_wrapper=AI_REVIEW_JSON_SCHEMA_WRAPPER,
    )
    if error:
        return None, error

    result = _parse_review_json(content)
    if result is None:
        return None, "模型返回格式异常"

    return result, None


MOCK_REVIEWS = {
    "finance": AIReviewResult(
        decision="reject",
        score=42,
        reason="价格过高，建议确认是否真的无法被现有设备替代。",
        comment="钱包已经在哭了，你听见了吗？",
    ),
    "practical": AIReviewResult(
        decision="approve",
        score=81,
        reason="存在明确使用场景，当前设备无法完全覆盖该需求。",
        comment="工具买到位，干活少受罪。",
    ),
    "consumer": AIReviewResult(
        decision="approve",
        score=93,
        reason="理由充分，新装备能显著提升使用体验。",
        comment="人生苦短，喜欢就买！",
    ),
}


async def _run_single_juror(
    client: httpx.AsyncClient,
    db: Session,
    request: PurchaseRequest,
    juror: dict,
    config: dict,
) -> AIReview:
    """为单个 AI 委员生成评审并写入数据库。"""
    if config.get("mock_mode", False):
        mock = MOCK_REVIEWS.get(juror["persona"])
        if mock:
            review = AIReview(
                request_id=request.id,
                model_name=juror["model_name"],
                persona=juror["persona"],
                decision=mock.decision,
                score=mock.score,
                reason=mock.reason,
                comment=mock.comment,
                prompt_version=1,
                error=None,
            )
            db.add(review)
            return review

    prompt = build_prompt(request, juror)
    result, error = await _call_llm(client, juror["model_name"], prompt, config)

    review = AIReview(
        request_id=request.id,
        model_name=juror["model_name"],
        persona=juror["persona"],
        decision=result.decision if result else None,
        score=result.score if result else None,
        reason=result.reason if result else None,
        comment=result.comment if result else None,
        prompt_version=1,
        error=error,
    )
    db.add(review)
    return review


async def run_ai_jury(db: Session, request: PurchaseRequest) -> list[AIReview]:
    """召集 AI 陪审团：删除旧记录，并发调用所有委员，写入新记录。"""
    # 清除旧记录
    db.query(AIReview).filter(AIReview.request_id == request.id).delete()
    db.commit()

    config = get_ai_jury_config(db)
    jurors = config.get("jurors", [])
    if not jurors:
        return []

    async with httpx.AsyncClient() as client:
        fallback_config = None
        if settings.AI_FALLBACK_ENABLED and settings.AI_FALLBACK_BASE_URL and settings.AI_FALLBACK_API_KEY:
            fallback_config = _build_fallback_config(config)
            # 主服务不可达时直接切换备用
            if not await _is_primary_healthy(client, config):
                logger.info("主 LLM 服务不可用，已切换至备用 API: %s", fallback_config["base_url"])
                config = fallback_config
                fallback_config = None
                jurors = config.get("jurors", [])

        tasks = [_run_single_juror(client, db, request, juror, config) for juror in jurors]
        reviews = await asyncio.gather(*tasks, return_exceptions=True)

        # 主服务可达但所有委员都报“模型未找到”时，也切换备用
        if fallback_config and reviews and all(
            (isinstance(r, AIReview) and r.error and r.error.startswith("模型未找到"))
            for r in reviews
        ):
            logger.info("主服务缺少模型，已切换至备用 API: %s", fallback_config["base_url"])
            # 清除主服务的错误记录，避免重复
            db.query(AIReview).filter(AIReview.request_id == request.id).delete()
            db.commit()
            config = fallback_config
            jurors = config.get("jurors", [])
            tasks = [_run_single_juror(client, db, request, juror, config) for juror in jurors]
            reviews = await asyncio.gather(*tasks, return_exceptions=True)

    # 把异常也记录为 error
    final_reviews = []
    for idx, review in enumerate(reviews):
        if isinstance(review, Exception):
            juror = jurors[idx]
            review = AIReview(
                request_id=request.id,
                model_name=juror["model_name"],
                persona=juror["persona"],
                decision=None,
                score=None,
                reason=None,
                comment=None,
                prompt_version=1,
                error=f"调用异常：{type(review).__name__}",
            )
            db.add(review)
        final_reviews.append(review)

    db.commit()

    # AI 评审完成后通知申请人
    dispatch_event(
        db,
        NotificationEvent(
            type=EVENT_AI_REVIEW_COMPLETED,
            request=request,
        ),
    )

    return final_reviews


def summarize_ai_jury(reviews: list[AIReview]) -> AIJurySummary:
    """根据 AI 评审结果统计综合结论。"""
    valid = [r for r in reviews if r.decision is not None and r.error is None]
    counts = {"approve": 0, "consider": 0, "reject": 0}
    total_score = 0
    for r in valid:
        counts[r.decision] = counts.get(r.decision, 0) + 1
        if r.score is not None:
            total_score += r.score

    average_score = round(total_score / len(valid), 1) if valid else None

    approve = counts["approve"]
    reject = counts["reject"]
    consider = counts["consider"]

    if valid and all(r.decision == "consider" for r in valid):
        verdict = "consider"
        verdict_label = "AI委员会建议再考虑"
    elif approve > reject:
        verdict = "approve"
        verdict_label = "AI委员会建议批准"
    elif reject > approve:
        verdict = "reject"
        verdict_label = "AI委员会建议驳回"
    elif approve == reject and approve > 0:
        verdict = "tie"
        verdict_label = "AI委员会陷入僵局"
    else:
        verdict = "consider"
        verdict_label = "AI委员会建议再考虑"

    return AIJurySummary(
        approve=approve,
        consider=consider,
        reject=reject,
        average_score=average_score,
        verdict=verdict,
        verdict_label=verdict_label,
    )


def decision_icon(decision: Optional[str]) -> str:
    mapping = {
        "approve": "✅",
        "consider": "⚠️",
        "reject": "❌",
    }
    return mapping.get(decision or "", "❓")


def decision_label(decision: Optional[str]) -> str:
    mapping = {
        "approve": "建议批准",
        "consider": "建议再考虑",
        "reject": "建议驳回",
    }
    return mapping.get(decision or "", "未知")


def build_ai_jury_response(db: Session, request: PurchaseRequest) -> AIJuryStatusResponse:
    """构建 AI 陪审团状态响应。"""
    reviews = request.ai_reviews or []
    summary = summarize_ai_jury(reviews)

    config = get_ai_jury_config(db)
    juror_map = {j["persona"]: j for j in config.get("jurors", [])}

    review_responses = []
    for r in reviews:
        juror = juror_map.get(r.persona, {})
        review_responses.append(
            AIReviewResponse(
                persona=r.persona,
                display_name=juror.get("display_name", r.persona),
                model_name=r.model_name,
                decision=r.decision,
                score=r.score,
                reason=r.reason,
                comment=r.comment,
                error=r.error,
            )
        )

    return AIJuryStatusResponse(
        request_id=request.id,
        enabled=config.get("enabled", True),
        reviews=review_responses,
        summary=summary,
    )
