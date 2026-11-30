"""Admin routes for tool, skill, knowledge and trace introspection."""

import hmac
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy import select

from app.api.dependencies import get_container
from app.api.report_page import build_report_html
from app.config.settings import Settings
from app.core.exceptions import UnauthorizedError
from app.repositories.models import MessageRow
from app.services.container import AppContainer
from app.skills.loader import load_skills

router = APIRouter(prefix="/admin", tags=["admin"])


async def require_admin(request: Request, container: AppContainer = Depends(get_container)) -> None:
    token = container.settings.admin_api_token.get_secret_value()
    if not token:
        if container.settings.app_env == "production":
            raise UnauthorizedError("admin API is disabled")
        return
    provided = request.headers.get("x-admin-token", "")
    if not hmac.compare_digest(provided, token):
        raise UnauthorizedError("invalid admin token")


@router.get("/tools", dependencies=[Depends(require_admin)])
async def list_tools(container: AppContainer = Depends(get_container)) -> dict:
    names = container.chat_service.registry.names()
    return {"tools": names, "count": len(names)}


@router.get("/skills", dependencies=[Depends(require_admin)])
async def list_skills() -> dict:
    return {"skills": load_skills()}


class LLMConfigPayload(BaseModel):
    api_key: str | None = None
    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-chat"


class LLMModelsPayload(BaseModel):
    api_key: str | None = None
    base_url: str = "https://api.deepseek.com"


@router.post("/llm-models", dependencies=[Depends(require_admin)])
async def fetch_llm_models(
    payload: LLMModelsPayload,
    container: AppContainer = Depends(get_container),
) -> dict:
    import httpx
    from fastapi import HTTPException

    raw_base = _clean_env_value(payload.base_url).rstrip("/") or "https://api.deepseek.com"
    if not raw_base.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Base URL 需以 http:// 或 https:// 开头")
    key = (
        _clean_env_value(payload.api_key)
        if payload.api_key is not None and payload.api_key.strip()
        else container.settings.deepseek_api_key.get_secret_value().strip()
    )
    if not key:
        raise HTTPException(status_code=400, detail="请先填写 API Key")

    candidates = [f"{raw_base}/models"]
    if not raw_base.endswith("/v1"):
        candidates.append(f"{raw_base}/v1/models")

    headers = {"Authorization": f"Bearer {key}"}
    last_error = "无法获取模型列表"
    async with httpx.AsyncClient(timeout=8.0) as client:
        for url in candidates:
            try:
                resp = await client.get(url, headers=headers)
            except httpx.HTTPError:
                last_error = "请求接口失败，请检查 Base URL 或网络"
                continue
            if resp.status_code == 401:
                raise HTTPException(status_code=401, detail="API Key 无效或无权限")
            if resp.status_code >= 400:
                last_error = f"接口返回 HTTP {resp.status_code}"
                continue
            try:
                data = resp.json()
            except ValueError:
                last_error = "接口返回不是有效的 JSON"
                continue
            items = data.get("data") if isinstance(data, dict) else None
            if not isinstance(items, list):
                last_error = "接口返回格式不包含模型列表"
                continue
            models = sorted(
                {
                    str(item["id"]).strip()
                    for item in items
                    if isinstance(item, dict) and item.get("id")
                }
            )
            return {"models": models}
    raise HTTPException(status_code=502, detail=last_error)


def _mask_key(raw: str) -> str:
    value = raw.strip()
    if not value:
        return ""
    if len(value) <= 8:
        return "****"
    return f"{value[:4]}...{value[-4:]}"


def _write_env_updates(env_path: Path, updates: dict[str, str]) -> None:
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in line:
            key = line.split("=", 1)[0].strip()
            if key in updates:
                out.append(f"{key}={updates[key]}")
                seen.add(key)
                continue
        out.append(line)
    for key, value in updates.items():
        if key not in seen:
            out.append(f"{key}={value}")
    env_path.write_text("\n".join(out) + "\n", encoding="utf-8")


def _clean_env_value(value: str) -> str:
    return value.replace("\r", "").replace("\n", "").strip()


@router.get("/llm-config", dependencies=[Depends(require_admin)])
async def get_llm_config(container: AppContainer = Depends(get_container)) -> dict:
    settings = container.settings
    raw_key = settings.deepseek_api_key.get_secret_value()
    return {
        "configured": settings.llm_configured,
        "api_key_masked": _mask_key(raw_key),
        "base_url": settings.deepseek_base_url,
        "model": settings.deepseek_model,
    }


@router.put("/llm-config", dependencies=[Depends(require_admin)])
async def update_llm_config(
    payload: LLMConfigPayload,
    container: AppContainer = Depends(get_container),
) -> dict:
    from pydantic import SecretStr

    current = container.settings
    base_url = _clean_env_value(payload.base_url) or "https://api.deepseek.com"
    model = _clean_env_value(payload.model) or "deepseek-chat"
    new_key = (
        _clean_env_value(payload.api_key)
        if payload.api_key is not None
        else current.deepseek_api_key.get_secret_value()
    )
    env_path = Path.cwd() / ".env"
    _write_env_updates(
        env_path,
        {
            "DEEPSEEK_API_KEY": new_key,
            "DEEPSEEK_BASE_URL": base_url,
            "DEEPSEEK_MODEL": model,
        },
    )
    updated = Settings(
        **{
            **current.model_dump(),
            "deepseek_api_key": SecretStr(new_key),
            "deepseek_base_url": base_url,
            "deepseek_model": model,
        }
    )
    await container.reload_llm(updated)
    return {
        "configured": updated.llm_configured,
        "api_key_masked": _mask_key(new_key),
        "base_url": updated.deepseek_base_url,
        "model": updated.deepseek_model,
    }


@router.get("/knowledge", dependencies=[Depends(require_admin)])
async def knowledge_stats(container: AppContainer = Depends(get_container)) -> dict:
    chunks = getattr(container.retriever, "_bm25", None)
    chunks = chunks._chunks if chunks is not None else []
    docs: dict[str, dict] = {}
    for chunk in chunks:
        item = docs.setdefault(
            chunk.document_id,
            {
                "document_id": chunk.document_id,
                "title": chunk.title,
                "category": getattr(chunk.category, "value", str(chunk.category)),
                "chunks": 0,
            },
        )
        item["chunks"] += 1
    return {
        "documents": len(docs),
        "chunks": len(chunks),
        "categories": dict(Counter(item["category"] for item in docs.values())),
        "documents_detail": sorted(docs.values(), key=lambda x: x["document_id"]),
    }


@router.get("/knowledge/{document_id}/chunks", dependencies=[Depends(require_admin)])
async def knowledge_document_chunks(
    document_id: str, container: AppContainer = Depends(get_container)
) -> dict:
    bm25 = getattr(container.retriever, "_bm25", None)
    all_chunks = bm25._chunks if bm25 is not None else []
    items = [
        {
            "chunk_id": c.chunk_id,
            "section": c.section or "",
            "chars": len(c.content),
            "content": c.content,
        }
        for c in all_chunks
        if c.document_id == document_id
    ]
    return {"document_id": document_id, "chunks": items}


@router.get("/knowledge/{document_id}/text", dependencies=[Depends(require_admin)])
async def knowledge_document_text(
    document_id: str, container: AppContainer = Depends(get_container)
) -> dict:
    from app.retrieval.chunking import document_id_from_path

    root = Path(container.settings.knowledge_dir)
    for path in sorted(root.glob("*.md")):
        if document_id_from_path(path, root=root) == document_id:
            return {
                "document_id": document_id,
                "content": path.read_text(encoding="utf-8", errors="replace"),
            }
    return {"document_id": document_id, "content": "", "error": "not_found"}


def _log_path() -> Path:
    return Path.cwd() / "data" / "local" / "app.log"


STEP_LABELS = {
    ("classify_intent", "classify"): "意图识别",
    ("route_complexity", "route"): "复杂度路由",
    ("retrieve_docs", "rewrite"): "查询改写",
    ("retrieve_docs", "grade"): "相关性打分",
    ("generate_answer", "generate"): "答案生成",
    ("check_faithfulness", "judge"): "忠实性校验",
    ("check_faithfulness", "correct"): "纠错重写",
    ("plan_tasks", "plan"): "任务规划",
    ("compact_memory", "summarize"): "记忆压缩",
}


def _chunk_rows(items: list[dict]) -> list[list[str]]:
    return [
        [
            str(item.get("chunk_id", "")),
            str(item.get("document_id", "")),
            str(item.get("section", "") or "-"),
            str(item.get("score", "-")),
            str(item.get("excerpt", "")),
        ]
        for item in items
    ]


def _step_payload(event: dict) -> dict | None:
    """把事件里的中间结果转成可展开的结构化详情。"""
    message = str(event.get("message", ""))
    groups: list[dict] = []

    if message == "queries_rewritten":
        missing = str(event.get("missing_aspect") or "")
        groups.append(
            {"title": "原句", "type": "text", "text": str(event.get("original_query") or "-")}
        )
        if event.get("contextual_question"):
            groups.append(
                {
                    "title": "带上下文的问题",
                    "type": "text",
                    "text": str(event.get("contextual_question")),
                }
            )
        if missing:
            groups.append({"title": "本轮带入的缺失角度", "type": "text", "text": missing})
        groups.append(
            {
                "title": "改写结果",
                "type": "list",
                "items": [str(q) for q in (event.get("queries") or [])],
            }
        )
        if missing:
            groups.append(
                {
                    "title": "缺口如何参与本轮改写",
                    "type": "list",
                    "items": [
                        f"上一轮评分判证据不足，输出缺失角度：{missing}",
                        "这个缺口不直接当搜索词，而是填进改写 prompt 的「仍缺少的信息」。",
                        "改写器看到缺口后，朝缺口方向生成上面的新查询，而不是重复第一轮通用词。",
                        "例：通用退货政策不够 → 带「定制品专属凭证要求」→ 改出「定制商品质量问题退货 专属凭证」。",
                    ],
                }
            )
        else:
            groups.append(
                {
                    "title": "说明 · 缺口如何参与改写",
                    "type": "list",
                    "items": [
                        "本轮没有带入缺口（首轮，或上一轮已判证据充分），改写器按原句 + 上下文生成候选。",
                        "多跳时若评分判证据不足，会输出「缺失角度」，填进下一轮改写 prompt 的「仍缺少的信息」。",
                        "改写器据此朝缺口方向改写，而不是重复第一轮的通用词。",
                        "关键：缺口进的是改写器的输入，不是检索器的输入——检索仍只用原句 + 第 1 条改写。",
                    ],
                }
            )
        groups.append(
            {
                "title": "说明 · 改写几条 ≠ 检索几条",
                "type": "list",
                "items": [
                    "改写器产出上面这些候选，但实际检索只取前 2 条：原句 + 第 1 条改写。",
                    "单跳：这 2 条各查一次，结果去重合并后精排，一次成型。",
                    "多跳：每轮都用这 2 条查，证据不够就带缺失角度改下一轮，循环补证据。",
                    "原句保关键词召回，改写提语义精度；其余改写留作候选，不参与本轮检索。",
                ],
            }
        )
    elif message == "intent_resolved":
        groups.append(
            {
                "title": "识别结果",
                "type": "list",
                "items": [
                    f"意图：{event.get('intent', '-')}",
                    f"置信度：{event.get('confidence', '-')}",
                    f"依据：{event.get('rationale', '-')}",
                ],
            }
        )
    elif message == "complexity_resolved":
        groups.append(
            {
                "title": "路由结果",
                "type": "list",
                "items": [
                    f"策略：{event.get('strategy', '-')}",
                    f"复杂度：{event.get('complexity', '-')}",
                    f"置信度：{event.get('confidence', '-')}",
                    f"依据：{event.get('rationale', '-')}",
                ],
            }
        )
    elif message == "grade_result":
        sufficient = bool(event.get("sufficient"))
        missing = str(event.get("missing_aspect") or "")
        groups.append(
            {
                "title": "相关性判定",
                "type": "list",
                "items": [
                    f"相关：{'是' if event.get('relevant') else '否'}",
                    f"证据充分：{'是' if sufficient else '否'}",
                    f"缺失角度：{missing or '-'}",
                    f"依据：{event.get('rationale', '-')}",
                ],
            }
        )
        if sufficient:
            groups.append(
                {
                    "title": "判定结果",
                    "type": "text",
                    "text": "证据充分，循环结束，不再检索下一轮。",
                }
            )
        else:
            groups.append(
                {
                    "title": "判定结果 · 触发下一轮",
                    "type": "list",
                    "items": [
                        "证据不足，触发多跳：把上面的缺失角度传给下一轮改写器。",
                        "缺口填进改写 prompt 的「仍缺少的信息」，引导改写朝缺口方向走。",
                        "改写器据此生成新查询，再检索补证据；证据累积不清空，最多 3 轮。",
                        f"本轮输出的缺失角度：{missing or '（未给出，用默认兜底）'}",
                    ],
                }
            )
    elif message == "answer_generated":
        groups.append(
            {
                "title": "生成结果",
                "type": "list",
                "items": [
                    f"回答字数：{event.get('chars', '-')}",
                    f"引用文档数：{event.get('citations', '-')}",
                    f"是否拒答：{'是' if event.get('refused') else '否'}",
                ],
            }
        )
    elif message == "faithfulness_result":
        groups.append(
            {
                "title": "忠实性判定",
                "type": "list",
                "items": [
                    f"是否忠于证据：{'是' if event.get('supported') else '否'}",
                    f"依据：{event.get('rationale', '-')}",
                    f"疑似幻觉片段：{event.get('spans') or '-'}",
                ],
            }
        )
    elif message == "hybrid_retrieval_completed":
        columns = ["Chunk", "文档", "小节", "分数", "摘要"]
        for title, key in (
            ("BM25 召回", "lexical_items"),
            ("bge 向量召回", "dense_items"),
            ("RRF 融合后", "fused_items"),
        ):
            items = event.get(key) or []
            if items:
                groups.append(
                    {
                        "title": f"{title}（{len(items)} 条）",
                        "type": "table",
                        "columns": columns,
                        "rows": _chunk_rows(items),
                    }
                )
    elif message == "skill_matched":
        groups.append(
            {
                "title": "匹配结果",
                "type": "list",
                "items": [
                    f"Skill：{event.get('skill') or '未命中（走通用工具集）'}",
                    f"命中方式：{event.get('match_by', '-')}",
                    f"触发词：{event.get('trigger') or '-'}",
                    f"意图：{event.get('intent', '-')}",
                ],
            }
        )
        allowed = event.get("allowed_tools") or []
        if allowed:
            groups.append(
                {
                    "title": "放行给模型的工具候选",
                    "type": "list",
                    "items": [str(t) for t in allowed],
                }
            )
        steps = event.get("skill_steps") or []
        if steps:
            groups.append(
                {"title": "Skill 预设步骤", "type": "list", "items": [str(s) for s in steps]}
            )
        groups.append(
            {
                "title": "说明",
                "type": "text",
                "text": (
                    "Skill 是预设流程：命中后用触发词/意图限定模型可选的工具范围，并把流程步骤写进 planner 提示词。"
                    "模型仍从放行工具里按 description 自行选择，Skill 不直接指定调用哪个工具。"
                ),
            }
        )
    elif message == "plan_created":
        groups.append(
            {
                "title": "规划结果",
                "type": "list",
                "items": [
                    f"选中工具：{'、'.join(str(t) for t in (event.get('steps') or [])) or '无'}",
                    f"待确认：{event.get('pending_action') or '无'}",
                    f"风险：{event.get('risk') or '-'}",
                    f"来源：{event.get('rationale', '-')}",
                ],
            }
        )
        groups.append(
            {
                "title": "说明",
                "type": "text",
                "text": (
                    "模型读完每个工具的 description（何时用/何时不用/优先谁）后，从放行工具里挑出本次要调的。"
                    "选中不等于执行：写操作在这里先挂成待确认动作。"
                ),
            }
        )
    elif message == "tool_arguments_validated":
        groups.append(
            {
                "title": "参数校验",
                "type": "list",
                "items": [
                    f"工具：{event.get('tool', '-')}",
                    f"校验模型：{event.get('model', '-')}",
                    f"字段：{'、'.join(str(f) for f in (event.get('fields') or []))}",
                ],
            }
        )
        args = event.get("arguments") or {}
        groups.append(
            {
                "title": "校验后的参数",
                "type": "table",
                "columns": ["字段", "值"],
                "rows": [[str(k), str(v)] for k, v in args.items()],
            }
        )
        groups.append(
            {
                "title": "说明",
                "type": "text",
                "text": (
                    "Pydantic 按 input_model 校验：长度、正则、必填。不合规在这里就被拦下，进不了业务代码。"
                    "这一层只管格式，订单归属/状态是否允许由执行层的归属校验负责。"
                ),
            }
        )
    elif message == "ownership_check":
        groups.append(
            {
                "title": "归属校验",
                "type": "list",
                "items": [
                    f"订单：{event.get('order_id', '-')}",
                    f"当前用户：{event.get('user_id', '-')}",
                    f"订单归属：{event.get('owner') or '-'}",
                    f"订单状态：{event.get('status') or '-'}",
                    f"结果：{'通过' if event.get('passed') else '拒绝'}",
                ]
                + ([f"拒绝原因：{event.get('reason')}"] if event.get("reason") else []),
            }
        )
        groups.append(
            {
                "title": "说明",
                "type": "text",
                "text": (
                    "每个订单类工具执行前先查订单归属：只返回当前用户自己的订单，查不到或不属于就按 not-found 拒绝，"
                    "防止模型即使传对订单号也能越权操作他人订单。"
                ),
            }
        )
    elif message == "idempotency_hit":
        groups.append(
            {
                "title": "幂等命中",
                "type": "list",
                "items": [
                    f"工具：{event.get('tool', '-')}",
                    f"幂等键：{event.get('key', '-')}",
                    f"复用结果：{event.get('result', '-')}",
                ],
            }
        )
        groups.append(
            {
                "title": "说明",
                "type": "text",
                "text": (
                    "确认后执行时先按幂等键查已执行记录，命中就直接复用上次结果，不重复扣款/建单。用户重试同一确认不会执行两次。"
                ),
            }
        )
    elif message == "tool_executed":
        out = event.get("output")
        items = [
            f"工具：{event.get('tool', '-')}",
            f"成功：{'是' if event.get('success') else '否'}",
            f"风险：{event.get('risk', '-')}",
        ]
        if event.get("error"):
            items.append(f"错误：{event.get('error')}")
        groups.append({"title": "执行结果", "type": "list", "items": items})
        if out:
            groups.append(
                {
                    "title": "工具返回",
                    "type": "table",
                    "columns": ["字段", "值"],
                    "rows": [[str(k), str(v)] for k, v in out.items()]
                    if isinstance(out, dict)
                    else [["结果", str(out)]],
                }
            )
        groups.append(
            {
                "title": "说明",
                "type": "text",
                "text": (
                    "返回值按工具 description 的克制措辞处理：退款/退货返回 status=requested 表示已受理，不代表已到账；"
                    "生成答案时模型据此只说『已提交申请』，不会说『钱已退回』。"
                ),
            }
        )
    elif message == "rerank_completed":
        columns = ["Chunk", "文档", "小节", "分数", "摘要"]
        input_items = event.get("input_items") or []
        output_items = event.get("output_items") or []
        if input_items:
            groups.append(
                {
                    "title": f"精排输入（{len(input_items)} 条）",
                    "type": "table",
                    "columns": columns,
                    "rows": _chunk_rows(input_items),
                }
            )
        if output_items:
            groups.append(
                {
                    "title": f"精排输出（{len(output_items)} 条）",
                    "type": "table",
                    "columns": ["Rank", "Chunk", "文档", "小节", "分数", "摘要"],
                    "rows": [
                        [str(i.get("rank", "")), *row]
                        for i, row in zip(output_items, _chunk_rows(output_items), strict=False)
                    ],
                }
            )

    return {"groups": groups} if groups else None


def _trace_step(
    event: dict,
    results: dict[tuple[str, str], str] | None = None,
    result_payloads: dict[tuple[str, str], dict] | None = None,
) -> dict | None:
    name = event.get("name")
    message = str(event.get("message", ""))
    asctime = str(event.get("asctime", ""))
    time = asctime[11:23] if len(asctime) >= 23 else asctime

    if name == "httpx" and "chat/completions" in message and "200 OK" in message:
        return {
            "time": time,
            "stage": "LLM 调用（旧日志）",
            "detail": "仅记录 HTTP 200，无步骤标签",
            "duration": "",
            "kind": "llm",
        }
    if message == "chat_started":
        return {
            "time": time,
            "stage": "用户问题",
            "detail": str(event.get("query", "")),
            "duration": "",
            "kind": "query",
        }
    if message == "llm_call_finished":
        node = str(event.get("node") or "")
        operation = str(event.get("operation") or "")
        label = STEP_LABELS.get((node, operation), f"LLM 调用（{node or '未知'}）")
        detail = (results or {}).get((node, operation), "调用完成")
        if event.get("success") is False:
            detail += " · 失败"
        return {
            "time": time,
            "stage": label,
            "detail": detail,
            "duration": f"{event.get('elapsed_ms', 0)} ms",
            "kind": "llm",
            "payload": (result_payloads or {}).get((node, operation)),
        }
    if message == "guardrail_passed":
        return {
            "time": time,
            "stage": "输入护栏",
            "detail": "通过注入与范围检查",
            "duration": "",
            "kind": "other",
        }
    if message == "skill_matched":
        skill = event.get("skill") or "未命中"
        by = event.get("match_by", "-")
        detail = f"Skill {skill} · {by}"
        if event.get("trigger"):
            detail += f" · 触发词「{event.get('trigger')}」"
        return {
            "time": time,
            "stage": "选 Skill",
            "detail": detail,
            "duration": "",
            "kind": "other",
            "payload": _step_payload(event),
        }
    if message == "plan_created":
        tools = event.get("steps") or []
        pending = event.get("pending_action") or ""
        detail = "工具：" + ("、".join(str(t) for t in tools) if tools else "无")
        if pending:
            detail += f" · 待确认：{pending}（{event.get('risk', '-')}）"
        return {
            "time": time,
            "stage": "规划结果",
            "detail": detail,
            "duration": "",
            "kind": "plan",
            "payload": _step_payload(event),
        }
    if message == "tool_arguments_validated":
        return {
            "time": time,
            "stage": "参数校验",
            "detail": f"{event.get('tool', '-')} · {event.get('model', '-')} 通过",
            "duration": "",
            "kind": "other",
            "payload": _step_payload(event),
        }
    if message == "ownership_check":
        passed = bool(event.get("passed"))
        detail = f"{event.get('order_id', '-')} · 用户 {event.get('user_id', '-')} · {'通过' if passed else '拒绝'}"
        return {
            "time": time,
            "stage": "归属校验",
            "detail": detail,
            "duration": "",
            "kind": "confirm",
            "payload": _step_payload(event),
        }
    if message == "idempotency_hit":
        return {
            "time": time,
            "stage": "幂等命中",
            "detail": f"{event.get('tool', '-')} · 复用上次结果",
            "duration": "",
            "kind": "confirm",
            "payload": _step_payload(event),
        }
    if message == "tool_executed":
        if event.get("success"):
            detail = f"工具 {event.get('tool', '-')} · 风险 {event.get('risk', '-')}"
        else:
            detail = f"工具 {event.get('tool', '-')} 失败：{event.get('error', '-')}"
        return {
            "time": time,
            "stage": "工具执行",
            "detail": detail,
            "duration": "",
            "kind": "tool",
            "payload": _step_payload(event),
        }
    if message == "confirmation_required":
        return {
            "time": time,
            "stage": "待人工确认",
            "detail": f"{event.get('tool', '-')} · 风险 {event.get('risk', '-')} · {event.get('action_id', '-')}",
            "duration": "",
            "kind": "confirm",
        }
    if message == "confirmation_resolved":
        return {
            "time": time,
            "stage": "确认执行",
            "detail": f"{event.get('tool', '-')} · 风险 {event.get('risk', '-')}",
            "duration": "",
            "kind": "confirm",
        }
    if message == "rerank_completed":
        return {
            "time": time,
            "stage": "精排完成",
            "detail": f"候选 {event.get('candidates', '-')} 条（去重）→ 保留 {event.get('top_n', '-')} 条 · 最高分 {event.get('top_score', '-')}",
            "duration": "",
            "kind": "rerank",
            "payload": _step_payload(event),
        }
    if message == "hybrid_retrieval_completed":
        fused = event.get("fused", "-")
        top_k = event.get("top_k", "-")
        kept = min(fused, top_k) if isinstance(fused, int) and isinstance(top_k, int) else top_k
        return {
            "time": time,
            "stage": "混合召回",
            "detail": f"BM25 {event.get('lexical', '-')} 条 + bge {event.get('dense', '-')} 条 → RRF 去重 {fused} 条 → 取前 {kept} 条",
            "duration": f"{event.get('latency_ms', 0)} ms",
            "kind": "retrieval",
            "payload": _step_payload(event),
        }
    if message == "cross_encoder_loading":
        return {
            "time": time,
            "stage": "精排模型加载",
            "detail": f"{event.get('model', '-')} · {event.get('device', '-')}",
            "duration": "",
            "kind": "rerank",
        }
    if message == "chat_completed":
        return {
            "time": time,
            "stage": "回答完成",
            "detail": f"策略={event.get('strategy', '-')} · 意图={event.get('intent', '-')}",
            "duration": f"{event.get('latency_ms', 0)} ms",
            "kind": "done",
        }
    if message.startswith("llm_execution_finished"):
        match = re.search(
            r"logical_calls=(\d+).*?known_tokens=(\d+)",
            message,
        )
        calls = match.group(1) if match else "?"
        tokens = match.group(2) if match else "?"
        return {
            "time": time,
            "stage": "用量记账",
            "detail": f"LLM 调用 {calls} 次 · tokens {tokens}",
            "duration": "",
            "kind": "ledger",
        }
    if (
        message.startswith("ingest_")
        or message.startswith("local_embedding")
        or message.startswith("cross_encoder_loading")
    ):
        return None
    return None


def _is_legacy_llm_step(step: dict) -> bool:
    return step.get("stage") == "LLM 调用（旧日志）"


@router.get("/trace/{trace_id}", dependencies=[Depends(require_admin)])
async def trace_replay(trace_id: str) -> dict:
    path = _log_path()
    events: list[dict] = []
    if path.exists():
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get("trace_id") == trace_id:
                events.append(event)

    # 把「结果」附到对应的 LLM 步骤上，避免每一行都只显示“调用完成”
    results: dict[tuple[str, str], dict] = {}
    overview_intent = ""
    overview_strategy = ""
    for event in events:
        if (
            event.get("name") == "app.services.chat_service"
            and event.get("message") == "chat_completed"
        ):
            overview_intent = str(event.get("intent") or "")
            overview_strategy = str(event.get("strategy") or "")

    # 旧日志没有细项事件时，用请求总览兜底，至少能看出意图和策略
    if overview_intent:
        results[("classify_intent", "classify")] = {
            "detail": f"意图 {overview_intent}",
            "stage": "意图识别",
            "kind": "llm",
            "time": "",
        }
    if overview_strategy:
        complexity_by_strategy = {
            "single": "single_hop",
            "multi": "multi_hop",
            "agent": "tool_required",
            "direct": "simple",
            "refuse": "out_of_scope",
        }
        results[("route_complexity", "route")] = {
            "detail": f"策略 {overview_strategy} · 复杂度 {complexity_by_strategy.get(overview_strategy, '-')}",
            "stage": "复杂度路由",
            "kind": "llm",
            "time": "",
        }

    for event in events:
        message = str(event.get("message", ""))
        ts = event.get("asctime", "")[11:23]
        if message == "intent_resolved":
            results[("classify_intent", "classify")] = {
                "detail": f"意图 {event.get('intent', '-')}",
                "stage": "意图识别",
                "kind": "llm",
                "time": ts,
                "payload": _step_payload(event),
            }
        elif message == "complexity_resolved":
            results[("route_complexity", "route")] = {
                "detail": f"策略 {event.get('strategy', '-')} · 复杂度 {event.get('complexity', '-')}",
                "stage": "复杂度路由",
                "kind": "llm",
                "time": ts,
                "payload": _step_payload(event),
            }
        elif message == "queries_rewritten":
            queries = [str(q) for q in (event.get("queries") or [])]
            missing = str(event.get("missing_aspect") or "")
            detail = f"改写为 {len(queries)} 条子查询"
            if missing:
                detail += f" · 带缺口改写：{missing[:24]}"
            results[("retrieve_docs", "rewrite")] = {
                "detail": detail,
                "stage": "查询改写",
                "kind": "llm",
                "time": ts,
                "payload": _step_payload(event),
            }
        elif message == "grade_result":
            detail = f"证据充分 {'是' if event.get('sufficient') else '否'} · 相关 {'是' if event.get('relevant') else '否'}"
            if not event.get("sufficient"):
                detail += " · 触发下一轮补证据"
            results[("retrieve_docs", "grade")] = {
                "detail": detail,
                "stage": "相关性打分",
                "kind": "llm",
                "time": ts,
                "payload": _step_payload(event),
            }
        elif message == "plan_created":
            tools = event.get("steps") or []
            results[("plan_tasks", "plan")] = {
                "detail": "选中工具：" + ("、".join(str(t) for t in tools) if tools else "无"),
                "stage": "任务规划",
                "kind": "llm",
                "time": ts,
                "payload": _step_payload(event),
            }
        elif message == "answer_generated":
            results[("generate_answer", "generate")] = {
                "detail": f"回答 {event.get('chars', '-')} 字 · 引用 {event.get('citations', '-')} 条",
                "stage": "答案生成",
                "kind": "llm",
                "time": ts,
                "payload": _step_payload(event),
            }
        elif message == "faithfulness_result":
            results[("check_faithfulness", "judge")] = {
                "detail": f"忠实性 {'通过' if event.get('supported') else '未通过'}",
                "stage": "忠实性校验",
                "kind": "llm",
                "time": ts,
                "payload": _step_payload(event),
            }
    llm_keys = {
        (str(event.get("node") or ""), str(event.get("operation") or ""))
        for event in events
        if event.get("message") == "llm_call_finished"
    }
    result_details = {key: value["detail"] for key, value in results.items()}
    result_payloads: dict[tuple[str, str], Any] = {
        key: value.get("payload") for key, value in results.items()
    }

    steps: list[dict] = []
    legacy_llm_steps: list[dict] = []
    has_tagged_llm_steps = False
    summary = {
        "query": "-",
        "answer": "",
        "strategy": "-",
        "intent": "-",
        "latency_ms": "-",
        "llm_calls": "-",
        "tokens": "-",
        "user_id": "-",
        "session_id": "-",
        "request_id": "-",
        "history_turns": "-",
    }
    for event in events:
        step = _trace_step(event, result_details, result_payloads)
        if step is not None:
            if _is_legacy_llm_step(step):
                legacy_llm_steps.append(step)
            else:
                if step.get("kind") == "llm":
                    has_tagged_llm_steps = True
                steps.append(step)
        message = str(event.get("message", ""))
        if message == "chat_started":
            summary["query"] = str(event.get("query", "-"))
            summary["user_id"] = str(event.get("user_id", "-") or "-")
            summary["session_id"] = str(event.get("session_id", "-") or "-")
            summary["history_turns"] = str(event.get("history_turns", "-"))
            summary["request_id"] = str(event.get("request_id", "-") or "-")
        if event.get("name") == "app.services.chat_service" and message == "chat_completed":
            summary["strategy"] = str(event.get("strategy", "-"))
            summary["intent"] = str(event.get("intent", "-"))
            summary["latency_ms"] = str(event.get("latency_ms", "-"))
            summary["answer"] = str(event.get("answer", "") or "")
        if message.startswith("llm_execution_finished"):
            match = re.search(r"logical_calls=(\d+).*?known_tokens=(\d+)", message)
            if match:
                summary["llm_calls"] = match.group(1)
                summary["tokens"] = match.group(2)
    if not has_tagged_llm_steps:
        steps.extend(legacy_llm_steps)
    # 没有对应 LLM 步骤时（离线/旧日志），结果事件单独成行
    for key, value in results.items():
        if key not in llm_keys:
            steps.append(
                {
                    "time": value["time"],
                    "stage": value["stage"],
                    "detail": value["detail"],
                    "duration": "",
                    "kind": value["kind"],
                    "payload": value.get("payload"),
                }
            )
    # 空时间是兜底推算的步骤（如按 chat_completed 反推的意图/策略），排到末尾，
    # 避免它们因为空串排在真实事件之前，破坏执行顺序的可读性。
    steps.sort(key=lambda item: (not item.get("time", ""), item.get("time", "")))
    return {"trace_id": trace_id, "count": len(steps), "summary": summary, "steps": steps}


PANEL_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>知识库 · Adaptive RAG</title>
<style>
:root{--bg:#f7f7f8;--surface:#ffffff;--subtle:#f4f4f5;--border:rgba(24,24,27,.1);--soft:rgba(24,24,27,.06);--text:#18181b;--muted:#6b7280;--accent:#0f766e;--accent-soft:#f0fdfa;--primary:#18181b;--primary-text:#ffffff;--shadow:0 1px 3px rgba(0,0,0,.04)}
:root[data-theme="dark"]{color-scheme:dark;--bg:#141416;--surface:#1c1c1f;--subtle:#26262a;--border:rgba(255,255,255,.1);--soft:rgba(255,255,255,.06);--text:#f4f4f5;--muted:#9ca3af;--accent:#5eead4;--accent-soft:rgba(45,212,191,.12);--primary:#f4f4f5;--primary-text:#18181b;--shadow:0 1px 3px rgba(0,0,0,.3)}
*{box-sizing:border-box}
[hidden]{display:none!important}
body{margin:0;background:var(--bg);color:var(--text);font:14px/1.6 Inter,ui-sans-serif,-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;-webkit-font-smoothing:antialiased}
button,input{font:inherit}
.topbar{height:56px;background:var(--surface);border-bottom:1px solid var(--soft);position:sticky;top:0;z-index:10}
.topbar-in{max-width:1040px;height:100%;margin:0 auto;padding:0 24px;display:flex;align-items:center;gap:10px}
.brand-dot{width:24px;height:24px;border-radius:7px;background:var(--primary);color:var(--primary-text);display:inline-flex;align-items:center;justify-content:center;font-size:12px;font-weight:700}
.topbar b{font-size:14px;font-weight:600;letter-spacing:-.01em}
.topbar .sep{color:var(--muted);opacity:.5}
.topbar .sub{color:var(--muted);font-size:13px}
.topbar-right{margin-left:auto;display:flex;align-items:center;gap:8px}
.btn{height:32px;padding:0 12px;border-radius:8px;border:1px solid var(--border);background:var(--surface);color:var(--text);font-size:12px;font-weight:500;cursor:pointer;display:inline-flex;align-items:center;gap:6px;transition:background .12s,border-color .12s}
.btn:hover{background:var(--subtle)}
.btn-primary{background:var(--primary);color:var(--primary-text);border-color:var(--primary)}
.btn-primary:hover{opacity:.88;background:var(--primary)}
.wrap{max-width:1040px;margin:0 auto;padding:28px 24px 64px;display:grid;gap:24px}
.cards{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}
.card{background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:16px 20px;box-shadow:var(--shadow)}
.card span{display:block;font-size:12px;color:var(--muted)}
.card b{display:block;margin-top:4px;font-size:26px;font-weight:600;letter-spacing:-.02em;font-variant-numeric:tabular-nums}
.panel{background:var(--surface);border:1px solid var(--border);border-radius:12px;box-shadow:var(--shadow);overflow:hidden}
.panel-head{padding:14px 18px;border-bottom:1px solid var(--soft);display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.panel-head h2{margin:0;font-size:14px;font-weight:600}
.panel-head .hint{color:var(--muted);font-size:12px}
.search-input{margin-left:auto;height:32px;width:min(260px,100%);padding:0 10px;border-radius:8px;border:1px solid var(--border);background:var(--bg);color:var(--text);font-size:12px;outline:none}
.search-input:focus{border-color:var(--accent)}
.tbl-wrap{max-height:400px;overflow:auto}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{padding:10px 18px;text-align:left;border-bottom:1px solid var(--soft)}
th{position:sticky;top:0;background:var(--surface);color:var(--muted);font-size:11px;font-weight:600;z-index:1;border-bottom:1px solid var(--border)}
tbody tr{cursor:pointer;transition:background .1s}
tbody tr:hover{background:var(--subtle)}
tbody tr:last-child td{border-bottom:0}
.cat-pill{display:inline-block;padding:2px 8px;border-radius:999px;background:var(--subtle);color:var(--muted);font-size:11px}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px}
.empty{color:var(--muted);font-size:13px;padding:8px 0}
.doc-pre{margin:0;padding:22px;white-space:pre-wrap;word-break:break-word;font:13px/1.75 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;color:var(--text)}
.tabs{margin-left:auto;display:inline-flex;padding:2px;border-radius:8px;background:var(--subtle);border:1px solid var(--soft);gap:2px}
.tab-btn{height:26px;padding:0 11px;border:0;border-radius:6px;background:transparent;color:var(--muted);font-size:12px;font-weight:500;cursor:pointer;transition:background .12s,color .12s}
.tab-btn.active{background:var(--surface);color:var(--text);box-shadow:0 1px 2px rgba(0,0,0,.06)}
.chunks-wrap{padding:16px 18px;display:grid;gap:10px}
.chunk-card{border:1px solid var(--border);border-radius:10px;background:var(--bg);overflow:hidden}
.chunk-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:8px 12px;background:var(--subtle);border-bottom:1px solid var(--soft);font-size:11.5px}
.chunk-id{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;color:var(--accent);font-weight:500}
.chunk-sec{color:var(--text);font-weight:500}
.chunk-len{margin-left:auto;color:var(--muted);font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
.chunk-body{margin:0;padding:12px 14px;white-space:pre-wrap;word-break:break-word;font:13px/1.7 ui-sans-serif,-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC",sans-serif;color:var(--text)}
@media(max-width:720px){.cards{grid-template-columns:1fr}.wrap{padding:18px 14px 48px}}
</style></head><body>
<header class="topbar"><div class="topbar-in">
  <span class="brand-dot">A</span><b>Adaptive RAG</b><span class="sep">/</span><span class="sub">知识库</span>
  <div class="topbar-right">
    <button class="btn" id="fsBtn" onclick="toggleFs()">全屏</button>
    <button class="btn" id="themeBtn" onclick="toggleTheme()">深色</button>
    <a class="btn" href="/" style="text-decoration:none">返回工作台</a>
  </div>
</div></header>
<main class="wrap" id="panelView">
  <section class="cards">
    <div class="card"><span>知识文档</span><b id="docs">—</b></div>
    <div class="card"><span>切块总数</span><b id="chunks">—</b></div>
    <div class="card"><span>业务类目</span><b id="cats">—</b></div>
  </section>
  <section class="panel">
    <div class="panel-head"><h2>知识库文档</h2><span class="hint">点击任意行查看原文</span><input class="search-input" id="docFilter" placeholder="筛选文档名或类目…"></div>
    <div class="tbl-wrap"><table id="tbl"><thead><tr><th>文档 ID</th><th>类目</th><th>切块数</th></tr></thead><tbody></tbody></table></div>
  </section>
</main>
<main class="wrap" id="docView" hidden>
  <section class="panel">
    <div class="panel-head">
      <button class="btn" onclick="history.back()">← 返回列表</button>
      <h2 id="docTitle" class="mono"></h2>
      <div class="tabs">
        <button class="tab-btn active" id="tabChunks" onclick="switchTab('chunks')">切块</button>
        <button class="tab-btn" id="tabFull" onclick="switchTab('full')">全文</button>
      </div>
    </div>
    <div class="chunks-wrap" id="chunkList"></div>
    <pre class="doc-pre" id="docBody" hidden></pre>
  </section>
</main>
<script>
const base='/api/v1/admin';
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function applyTheme(t){document.documentElement.dataset.theme=t;try{localStorage.setItem('adaptive-rag-theme',t);}catch(e){}document.getElementById('themeBtn').textContent=t==='dark'?'浅色':'深色';}
function toggleTheme(){applyTheme(document.documentElement.dataset.theme==='dark'?'light':'dark');}
function toggleFs(){if(document.fullscreenElement){document.exitFullscreen?.().catch(()=>{});}else{document.documentElement.requestFullscreen?.().catch(()=>{});}}
document.addEventListener('fullscreenchange',()=>{const b=document.getElementById('fsBtn');if(b)b.textContent=document.fullscreenElement?'退出全屏':'全屏';});
applyTheme((()=>{try{return localStorage.getItem('adaptive-rag-theme')==='dark'?'dark':'light';}catch(e){return 'light';}})());
if(window.self!==window.top){const tb=document.querySelector('.topbar');if(tb)tb.hidden=true;}
let allDocs=[];
function renderDocs(q){
  const kw=(q||'').trim().toLowerCase();
  const rows=allDocs.filter(x=>!kw||x.document_id.toLowerCase().includes(kw)||String(x.category||'').toLowerCase().includes(kw));
  document.querySelector('#tbl tbody').innerHTML=rows.length?rows.map(x=>
    `<tr onclick="viewDoc('${esc(x.document_id)}')"><td class="mono">${esc(x.document_id)}</td><td><span class="cat-pill">${esc(x.category)}</span></td><td class="mono">${esc(x.chunks)}</td></tr>`).join(''):'<tr><td colspan="3" class="empty" style="padding:18px">没有匹配的文档</td></tr>';
}
document.getElementById('docFilter').addEventListener('input',e=>renderDocs(e.target.value));
fetch(base+'/knowledge').then(r=>r.json()).then(d=>{
  document.getElementById('docs').textContent=d.documents;
  document.getElementById('chunks').textContent=d.chunks;
  document.getElementById('cats').textContent=Object.keys(d.categories||{}).length;
  allDocs=d.documents_detail||[];
  renderDocs('');
}).catch(()=>{document.querySelector('#tbl tbody').innerHTML='<tr><td colspan="3" class="empty" style="padding:18px">知识库加载失败</td></tr>';});
function switchTab(mode){
  const isChunks=mode==='chunks';
  document.getElementById('tabChunks').classList.toggle('active',isChunks);
  document.getElementById('tabFull').classList.toggle('active',!isChunks);
  document.getElementById('chunkList').hidden=!isChunks;
  document.getElementById('docBody').hidden=isChunks;
}
function viewDoc(id){history.pushState({doc:id},'','?doc='+encodeURIComponent(id));showDoc(id);}
function showDoc(id){
  document.getElementById('docTitle').textContent=id;
  document.getElementById('chunkList').innerHTML='<div class="empty">加载中…</div>';
  document.getElementById('docBody').textContent='加载中…';
  document.getElementById('tabChunks').textContent='切块';
  switchTab('chunks');
  document.getElementById('panelView').hidden=true;
  document.getElementById('docView').hidden=false;
  window.scrollTo(0,0);
  fetch(base+'/knowledge/'+encodeURIComponent(id)+'/chunks').then(r=>r.json()).then(d=>{
    const items=d.chunks||[];
    document.getElementById('tabChunks').textContent='切块（'+items.length+'）';
    document.getElementById('chunkList').innerHTML=items.length?items.map(c=>
      `<article class="chunk-card"><div class="chunk-head"><span class="chunk-id">${esc(c.chunk_id)}</span>${c.section?`<span class="chunk-sec">${esc(c.section)}</span>`:''}<span class="chunk-len">${esc(c.chars)} 字</span></div><div class="chunk-body">${esc(c.content)}</div></article>`
    ).join(''):'<div class="empty">暂无切块数据</div>';
  }).catch(()=>{document.getElementById('chunkList').innerHTML='<div class="empty">切块加载失败</div>';});
  fetch(base+'/knowledge/'+encodeURIComponent(id)+'/text').then(r=>r.json()).then(d=>{
    document.getElementById('docBody').textContent=d.content||'文档不存在';
  }).catch(()=>{document.getElementById('docBody').textContent='原文加载失败';});
}
function showPanel(){document.getElementById('docView').hidden=true;document.getElementById('panelView').hidden=false;}
window.addEventListener('popstate',()=>{const m=location.search.match(/[?&]doc=([^&]+)/);if(m)showDoc(decodeURIComponent(m[1]));else showPanel();});
const init=location.search.match(/[?&]doc=([^&]+)/);if(init)showDoc(decodeURIComponent(init[1]));
</script></body></html>"""


@router.get("/panel", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
async def admin_panel() -> HTMLResponse:
    return HTMLResponse(PANEL_HTML)


async def _answer_from_db(summary: dict, container: AppContainer) -> str:
    """旧日志没有 answer 字段时，从会话库按 session_id 找回最近一条回答。"""
    session_id = str(summary.get("session_id") or "-")
    if session_id == "-":
        return ""
    try:
        async with container.session_factory() as db:
            result = await db.execute(
                select(MessageRow)
                .where(MessageRow.session_id == session_id, MessageRow.role == "assistant")
                .order_by(MessageRow.id.desc())
                .limit(1)
            )
            row = result.scalar_one_or_none()
            return row.content if row else ""
    except Exception:
        return ""


@router.get(
    "/report/{trace_id}", response_class=HTMLResponse, dependencies=[Depends(require_admin)]
)
async def answer_report(
    trace_id: str, container: AppContainer = Depends(get_container)
) -> HTMLResponse:
    """单次回答的全貌：改写、召回、向量图、精排、忠实度、多跳，可折叠。"""
    replay = await trace_replay(trace_id)
    summary = replay.get("summary") or {}
    answer = str(summary.get("answer") or "")
    if not answer:
        answer = await _answer_from_db(summary, container)
    return HTMLResponse(build_report_html(replay, answer))
