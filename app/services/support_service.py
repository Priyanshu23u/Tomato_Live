import json
import uuid

import httpx
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.exceptions import AppError
from app.models.order import OrderStatus
from app.models.user import User
from app.schemas.support import SupportChatRequest, SupportChatResponse, ToolCallTrace
from app.services.order_service import (
    get_order_for_user,
    get_order_tracking,
    transition_order_status,
)

TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "get_order_status",
            "description": "Fetch live order status and timestamps from PostgreSQL.",
            "parameters": {
                "type": "object",
                "properties": {"order_id": {"type": "string"}},
                "required": ["order_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_order_eta",
            "description": "Calculate dynamic ETA and remaining distance for an order.",
            "parameters": {
                "type": "object",
                "properties": {"order_id": {"type": "string"}},
                "required": ["order_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_cancel_eligibility",
            "description": "Check whether an order can be cancelled right now.",
            "parameters": {
                "type": "object",
                "properties": {"order_id": {"type": "string"}},
                "required": ["order_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "request_order_cancel",
            "description": "Cancel an eligible order in PostgreSQL.",
            "parameters": {
                "type": "object",
                "properties": {"order_id": {"type": "string"}},
                "required": ["order_id"],
            },
        },
    },
]


async def _execute_tool(
    tool_name: str,
    arguments: dict,
    db: AsyncSession,
    redis: Redis,
    user: User,
) -> dict:
    raw_oid = arguments.get("order_id")
    if not raw_oid:
        return {"error": "order_id is required"}
    try:
        order_id = uuid.UUID(str(raw_oid))
    except ValueError:
        return {"error": "Invalid order_id UUID"}

    try:
        if tool_name == "get_order_status":
            order = await get_order_for_user(db, order_id, user)
            return {
                "order_id": str(order.id),
                "status": order.status.value,
                "payment_status": order.payment_status,
                "assigned_rider_id": (
                    str(order.assigned_rider_id) if order.assigned_rider_id else None
                ),
                "total_amount_cents": order.total_amount_cents,
            }

        if tool_name == "get_order_eta":
            await get_order_for_user(db, order_id, user)
            tracking = await get_order_tracking(db, order_id)
            return {
                "order_id": str(tracking.order_id),
                "status": tracking.status.value,
                "eta_minutes": tracking.eta_minutes,
                "distance_km": tracking.distance_km,
                "rider_lat": tracking.rider_lat,
                "rider_lng": tracking.rider_lng,
            }

        if tool_name == "check_cancel_eligibility":
            order = await get_order_for_user(db, order_id, user)
            cancellable = order.status in (
                OrderStatus.CREATED,
                OrderStatus.PAYMENT_PENDING,
                OrderStatus.CONFIRMED,
                OrderStatus.DISPATCHING,
                OrderStatus.ASSIGNED,
            )
            return {
                "order_id": str(order.id),
                "status": order.status.value,
                "cancellable": cancellable,
                "reason": (
                    "Eligible for cancellation"
                    if cancellable
                    else f"Order in status {order.status.value} cannot be cancelled automatically"
                ),
            }

        if tool_name == "request_order_cancel":
            order = await transition_order_status(
                db, redis, order_id, OrderStatus.CANCELLED, actor=user
            )
            return {
                "order_id": str(order.id),
                "status": order.status.value,
                "cancelled": True,
            }

        return {"error": f"Unknown tool {tool_name}"}
    except AppError as exc:
        return {"error": exc.detail, "status_code": exc.status_code}


async def _deterministic_support(
    payload: SupportChatRequest,
    db: AsyncSession,
    redis: Redis,
    user: User,
) -> SupportChatResponse:
    traces: list[ToolCallTrace] = []
    text = payload.message.lower()

    if payload.order_id is None:
        return SupportChatResponse(
            reply=(
                "Please provide an `order_id` so I can look up your live order status, "
                "dynamic ETA, or cancellation eligibility."
            ),
            grounded=True,
            mode="deterministic_fallback",
            tool_calls=traces,
        )

    oid = str(payload.order_id)

    if "cancel" in text and ("confirm" in text or "please" in text or "now" in text):
        elig_res = await _execute_tool(
            "check_cancel_eligibility", {"order_id": oid}, db, redis, user
        )
        traces.append(
            ToolCallTrace(
                tool_name="check_cancel_eligibility",
                arguments={"order_id": oid},
                result=elig_res,
            )
        )
        if elig_res.get("cancellable"):
            cancel_res = await _execute_tool(
                "request_order_cancel", {"order_id": oid}, db, redis, user
            )
            traces.append(
                ToolCallTrace(
                    tool_name="request_order_cancel",
                    arguments={"order_id": oid},
                    result=cancel_res,
                )
            )
            return SupportChatResponse(
                reply=f"Order {oid} has been cancelled (status: {cancel_res.get('status')}).",
                grounded=True,
                mode="deterministic_fallback",
                tool_calls=traces,
            )
        reason_msg = elig_res.get("reason", elig_res.get("error"))
        return SupportChatResponse(
            reply=f"Order {oid} cannot be cancelled: {reason_msg}.",
            grounded=True,
            mode="deterministic_fallback",
            tool_calls=traces,
        )

    if "cancel" in text or "refund" in text:
        elig_res = await _execute_tool(
            "check_cancel_eligibility", {"order_id": oid}, db, redis, user
        )
        traces.append(
            ToolCallTrace(
                tool_name="check_cancel_eligibility",
                arguments={"order_id": oid},
                result=elig_res,
            )
        )
        return SupportChatResponse(
            reply=(
                f"Order {oid} is currently {elig_res.get('status')}. "
                f"{elig_res.get('reason', elig_res.get('error'))}."
            ),
            grounded=True,
            mode="deterministic_fallback",
            tool_calls=traces,
        )

    if "eta" in text or "where" in text or "long" in text or "track" in text or "arrive" in text:
        eta_res = await _execute_tool("get_order_eta", {"order_id": oid}, db, redis, user)
        traces.append(
            ToolCallTrace(tool_name="get_order_eta", arguments={"order_id": oid}, result=eta_res)
        )
        if "error" in eta_res:
            return SupportChatResponse(
                reply=f"Could not look up order {oid}: {eta_res['error']}.",
                grounded=True,
                mode="deterministic_fallback",
                tool_calls=traces,
            )
        return SupportChatResponse(
            reply=(
                f"Order {oid} is currently {eta_res['status']}. "
                f"Estimated arrival is {eta_res['eta_minutes']} minute(s) "
                f"({eta_res['distance_km']} km remaining)."
            ),
            grounded=True,
            mode="deterministic_fallback",
            tool_calls=traces,
        )

    status_res = await _execute_tool("get_order_status", {"order_id": oid}, db, redis, user)
    traces.append(
        ToolCallTrace(tool_name="get_order_status", arguments={"order_id": oid}, result=status_res)
    )
    if "error" in status_res:
        return SupportChatResponse(
            reply=f"Could not look up order {oid}: {status_res['error']}.",
            grounded=True,
            mode="deterministic_fallback",
            tool_calls=traces,
        )
    return SupportChatResponse(
        reply=(
            f"Order {oid} is currently {status_res['status']} "
            f"(payment: {status_res['payment_status']}, "
            f"assigned rider: {status_res['assigned_rider_id'] or 'pending'})."
        ),
        grounded=True,
        mode="deterministic_fallback",
        tool_calls=traces,
    )


async def handle_support_chat(
    payload: SupportChatRequest,
    db: AsyncSession,
    redis: Redis,
    user: User,
) -> SupportChatResponse:
    settings = get_settings()
    if not settings.LLM_API_KEY or not settings.LLM_API_URL:
        return await _deterministic_support(payload, db, redis, user)

    traces: list[ToolCallTrace] = []
    messages = [
        {
            "role": "system",
            "content": (
                "You are Tomato Live support. Always call backend tools before stating "
                "order status, ETA, or cancellation outcomes. Never invent data."
            ),
        },
        {
            "role": "user",
            "content": (
                f"order_id={payload.order_id}\nmessage={payload.message}"
                if payload.order_id
                else payload.message
            ),
        },
    ]

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                settings.LLM_API_URL,
                headers={"Authorization": f"Bearer {settings.LLM_API_KEY}"},
                json={
                    "model": settings.LLM_MODEL,
                    "messages": messages,
                    "tools": TOOL_DEFINITIONS,
                    "tool_choice": "auto",
                },
            )
            resp.raise_for_status()
            data = resp.json()
            choice = data["choices"][0]["message"]
            tool_calls = choice.get("tool_calls") or []
            if tool_calls:
                messages.append(choice)
                for tc in tool_calls:
                    fn_name = tc["function"]["name"]
                    fn_args = json.loads(tc["function"]["arguments"] or "{}")
                    result = await _execute_tool(fn_name, fn_args, db, redis, user)
                    traces.append(
                        ToolCallTrace(tool_name=fn_name, arguments=fn_args, result=result)
                    )
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc["id"],
                            "content": json.dumps(result),
                        }
                    )
                resp2 = await client.post(
                    settings.LLM_API_URL,
                    headers={"Authorization": f"Bearer {settings.LLM_API_KEY}"},
                    json={"model": settings.LLM_MODEL, "messages": messages},
                )
                resp2.raise_for_status()
                final_text = resp2.json()["choices"][0]["message"]["content"]
                return SupportChatResponse(
                    reply=final_text,
                    grounded=True,
                    mode="llm_tool_calling",
                    tool_calls=traces,
                )
            return SupportChatResponse(
                reply=choice.get("content") or "",
                grounded=True,
                mode="llm_tool_calling",
                tool_calls=traces,
            )
    except Exception:
        return await _deterministic_support(payload, db, redis, user)
