import asyncio
import json
import logging
from collections import defaultdict
from datetime import datetime
from typing import Optional

import httpx
from sqlalchemy.orm import Session
from sqlalchemy import func

from app.config import settings
from app.models import AIReview, PurchaseRequest, AIMonthlySummary, AITag
from app.schemas import AIMonthlyStats, AIMonthlyHighlight
from app.services.ai_jury import (
    call_llm_raw,
    get_ai_jury_config,
    _is_primary_healthy,
    _build_fallback_config,
)
from app.services.ai_tagging import compute_spending_structure

logger = logging.getLogger(__name__)

MONTHLY_COMMENT_SCHEMA = {
    "type": "object",
    "properties": {
        "comment": {"type": "string"},
    },
    "required": ["comment"],
    "additionalProperties": False,
}

MONTHLY_COMMENT_JSON_SCHEMA_WRAPPER = {
    "name": "monthly_comment",
    "strict": True,
    "schema": MONTHLY_COMMENT_SCHEMA,
}

MOCK_MONTHLY_COMMENT = "本月消费整体偏理性，大部分申请都经过了充分讨论。建议继续保持审慎态度，避免冲动消费。特别表扬几位在审批中提出建设性意见的委员们！"


def compute_monthly_ai_stats(db: Session, month: Optional[str] = None) -> AIMonthlyStats:
    """计算当月 AI 评审统计数据。"""
    if month is None:
        now = datetime.utcnow()
        month = now.strftime("%Y-%m")

    year, mon = month.split("-")
    month_start = datetime(int(year), int(mon), 1)
    if mon == "12":
        month_end = datetime(int(year) + 1, 1, 1)
    else:
        month_end = datetime(int(year), int(mon) + 1, 1)

    requests_query = db.query(PurchaseRequest).filter(
        PurchaseRequest.created_at >= month_start,
        PurchaseRequest.created_at < month_end,
    )
    request_ids = {r.id for r in requests_query.all()}

    if not request_ids:
        return AIMonthlyStats(
            month=month,
            has_reviews=False,
            review_count=0,
            reviewed_request_count=0,
            average_score=None,
            approve=0,
            consider=0,
            reject=0,
            approval_rate=None,
            highest=None,
            lowest=None,
            models=[],
        )

    reviews = db.query(AIReview).filter(
        AIReview.request_id.in_(request_ids),
        AIReview.error.is_(None),
        AIReview.decision.isnot(None),
    ).all()

    if not reviews:
        return AIMonthlyStats(
            month=month,
            has_reviews=False,
            review_count=0,
            reviewed_request_count=0,
            average_score=None,
            approve=0,
            consider=0,
            reject=0,
            approval_rate=None,
            highest=None,
            lowest=None,
            models=[],
        )

    counts = {"approve": 0, "consider": 0, "reject": 0}
    total_score = 0
    request_scores = defaultdict(list)
    models = set()

    for r in reviews:
        counts[r.decision] = counts.get(r.decision, 0) + 1
        if r.score is not None:
            total_score += r.score
            request_scores[r.request_id].append(r.score)
        models.add(r.model_name)

    avg_score = round(total_score / len(reviews), 1) if reviews else None
    valid_count = counts["approve"] + counts["reject"]
    approval_rate = round(counts["approve"] / valid_count * 100, 1) if valid_count > 0 else None

    request_avg = {}
    for rid, scores in request_scores.items():
        request_avg[rid] = sum(scores) / len(scores)

    highest = None
    lowest = None
    if request_avg:
        highest_rid = max(request_avg, key=request_avg.get)
        lowest_rid = min(request_avg, key=request_avg.get)

        highest_req = db.query(PurchaseRequest).filter(PurchaseRequest.id == highest_rid).first()
        lowest_req = db.query(PurchaseRequest).filter(PurchaseRequest.id == lowest_rid).first()

        if highest_req:
            highest = AIMonthlyHighlight(
                request_id=highest_rid,
                title=highest_req.title,
                average_score=round(request_avg[highest_rid], 1),
            )
        if lowest_rid != highest_rid and lowest_req:
            lowest = AIMonthlyHighlight(
                request_id=lowest_rid,
                title=lowest_req.title,
                average_score=round(request_avg[lowest_rid], 1),
            )

    return AIMonthlyStats(
        month=month,
        has_reviews=True,
        review_count=len(reviews),
        reviewed_request_count=len(request_scores),
        average_score=avg_score,
        approve=counts["approve"],
        consider=counts["consider"],
        reject=counts["reject"],
        approval_rate=approval_rate,
        highest=highest,
        lowest=lowest,
        models=sorted(models),
    )


def build_monthly_prompt(stats: AIMonthlyStats, db: Session, structure: Optional[dict] = None) -> str:
    """构建月度点评的 AI prompt，融入消费结构标签统计。"""
    year, mon = stats.month.split("-")
    month_label = f"{year}年{int(mon)}月"

    month_start = datetime(int(year), int(mon), 1)
    month_end = datetime(int(year) + 1, 1, 1) if mon == "12" else datetime(int(year), int(mon) + 1, 1)
    requests_query = db.query(PurchaseRequest).filter(
        PurchaseRequest.created_at >= month_start,
        PurchaseRequest.created_at < month_end,
    ).all()

    total_amount = sum(r.price * r.quantity for r in requests_query)
    approved_count = sum(1 for r in requests_query if r.status == "approved")
    rejected_count = sum(1 for r in requests_query if r.status == "rejected")
    approved_amount = sum(r.price * r.quantity for r in requests_query if r.status in ("approved", "purchased"))
    rejected_amount = sum(r.price * r.quantity for r in requests_query if r.status in ("rejected", "cancelled"))
    pending_amount = total_amount - approved_amount - rejected_amount

    tags = {}
    if requests_query:
        tag_rows = db.query(AITag).filter(AITag.request_id.in_([r.id for r in requests_query])).all()
        tags = {t.request_id: t for t in tag_rows}

    lines = []
    for r in requests_query[:20]:
        status_text = {"pending": "审批中", "approved": "已批准", "rejected": "被否决", "purchased": "已购买", "cancelled": "已撤回"}.get(r.status, r.status)
        line = f"- {r.title}：¥{r.price:.2f} x{r.quantity}，{status_text}"
        if r.id in {h.request_id for h in [stats.highest, stats.lowest] if h}:
            avg = stats.highest.average_score if stats.highest and stats.highest.request_id == r.id else None
            if avg is None and stats.lowest and stats.lowest.request_id == r.id:
                avg = stats.lowest.average_score
            if avg:
                line += f"（AI 均分 {avg}）"
        tag = tags.get(r.id)
        if tag:
            try:
                kws = json.loads(tag.keywords_json)
            except json.JSONDecodeError:
                kws = []
            kw_text = " ".join(f"#{k}" for k in kws)
            line += f"（{tag.category}｜{tag.necessity}" + (f"｜{kw_text}" if kw_text else "") + "）"
        lines.append(line)

    requests_text = "\n".join(lines) if lines else "（无申请记录）"

    structure_text = ""
    if structure and structure.get("tagged_count"):
        cat_lines = [
            f"- {c['category']}：¥{c['amount']:,.2f}（{c['count']} 笔，占已打标金额 {c['amount_pct']}%；"
            f"已购 ¥{c['approved_amount']:,.2f}，未通过 ¥{c['rejected_amount']:,.2f}，审批中 ¥{c['pending_amount']:,.2f}）"
            for c in structure["categories"][:5]
        ]
        necessity_text = " / ".join(f"{n['label']} {n['count']} 笔" for n in structure["necessity"])
        kw_text = "、".join(f"#{k['keyword']} x{k['count']}" for k in structure["top_keywords"][:8])
        structure_text = f"""
消费结构（来自 AI 审计员标签，已打标 {structure['tagged_count']} / {structure['request_count']} 笔）：
{chr(10).join(cat_lines)}
必要性分布：{necessity_text}
高频关键词：{kw_text}
"""

    return f"""你是一个私人购物审批委员会的首席 AI 评论员。

请根据以下{month_label}的消费数据，写一段不超过300字的月度消费点评。
要求：幽默风趣、一针见血，可以调侃但要有建设性。

{month_label}消费概况：
- 总申请数：{len(requests_query)} 笔
- 总金额：¥{total_amount:,.2f}
- 已批准：{approved_count} 笔
- 被否决：{rejected_count} 笔
- 已审批购买金额：¥{approved_amount:,.2f}（已批准+已购买）
- 未通过金额：¥{rejected_amount:,.2f}（被否决+已撤回）
- 审批中金额：¥{pending_amount:,.2f}
- AI 评审次数：{stats.review_count} 次
- AI 平均分：{stats.average_score or '--'} / 100
- AI 批准率：{stats.approval_rate or '--'}%

{f"🏅 最高分申请：{stats.highest.title}（{stats.highest.average_score}分）" if stats.highest else ""}
{f"💀 最低分申请：{stats.lowest.title}（{stats.lowest.average_score}分）" if stats.lowest else ""}
{structure_text}
申请明细：
{requests_text}

请用 JSON 输出，格式为：{{"comment": "你的月度点评"}}"""


async def generate_monthly_summary(db: Session, user_id: Optional[str] = None, month: Optional[str] = None) -> AIMonthlySummary:
    """生成并存储月度 AI 总结。"""
    config = get_ai_jury_config(db)
    if not config.get("enabled", True):
        raise ValueError("AI 陪审团功能已禁用")

    if month is None:
        month = datetime.utcnow().strftime("%Y-%m")

    year, mon = month.split("-")
    month_start = datetime(int(year), int(mon), 1)
    month_end = datetime(int(year) + 1, 1, 1) if mon == "12" else datetime(int(year), int(mon) + 1, 1)
    has_requests = db.query(PurchaseRequest.id).filter(
        PurchaseRequest.created_at >= month_start,
        PurchaseRequest.created_at < month_end,
    ).first()
    if not has_requests:
        raise ValueError("本月暂无购物申请")

    stats = compute_monthly_ai_stats(db, month)

    jurors = config.get("jurors", [])
    if not jurors:
        raise ValueError("未配置 AI 委员")

    if config.get("mock_mode", False):
        comment = MOCK_MONTHLY_COMMENT
        finance_juror = next((j for j in jurors if j.get("persona") == "finance"), None)
        model_name = (finance_juror or jurors[0]).get("model_name", "")
    else:
        structure = compute_spending_structure(db, month)
        prompt = build_monthly_prompt(stats, db, structure)

        async with httpx.AsyncClient() as client:
            active_config = config
            if settings.AI_FALLBACK_ENABLED and settings.AI_FALLBACK_BASE_URL and settings.AI_FALLBACK_API_KEY:
                fallback_config = _build_fallback_config(config)
                if not await _is_primary_healthy(client, config):
                    logger.info("主 LLM 服务不可用，已切换至备用 API: %s", fallback_config["base_url"])
                    active_config = fallback_config

            # 从生效配置选模型：备用配置会覆盖委员模型名
            active_jurors = active_config.get("jurors", [])
            finance_juror = next((j for j in active_jurors if j.get("persona") == "finance"), None)
            model_name = (finance_juror or active_jurors[0]).get("model_name", "")

            content, error = await call_llm_raw(
                client,
                model_name,
                prompt,
                active_config,
                system_prompt="你是一个购物审批委员会的首席 AI 评论员。请严格按用户要求的 JSON schema 输出。",
                schema_wrapper=MONTHLY_COMMENT_JSON_SCHEMA_WRAPPER,
            )

            if error:
                raise ValueError(f"AI 生成失败：{error}")

            try:
                data = json.loads(content)
                comment = data.get("comment", "")
                if not comment:
                    raise ValueError("AI 返回内容为空")
            except json.JSONDecodeError:
                raise ValueError("AI 返回格式异常")

    stats_json = json.dumps(stats.model_dump(), ensure_ascii=False)

    existing = db.query(AIMonthlySummary).filter(AIMonthlySummary.month == month).first()
    if existing:
        existing.comment = comment
        existing.stats_json = stats_json
        existing.model_name = model_name
        existing.user_id = user_id
        summary = existing
    else:
        summary = AIMonthlySummary(
            month=month,
            comment=comment,
            stats_json=stats_json,
            model_name=model_name,
            user_id=user_id,
        )
        db.add(summary)

    db.commit()
    db.refresh(summary)
    return summary
