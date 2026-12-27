import json
import uuid
from datetime import UTC, datetime

import httpx
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.exceptions import AppError
from app.models.dispatch import DispatchOffer, OfferStatus
from app.models.order import OrderStatus
from app.models.user import User
from app.schemas.support import SupportChatRequest, SupportChatResponse, ToolCallTrace
from app.services.order_service import get_order_for_user, get_order_tracking

TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "get_order_details",
            "description": (
                "Read-only lookup of order status, payment status, total, and assignment."
            ),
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
            "name": "get_order_timeline",
            "description": "Read-only lookup of order lifecycle timestamps and dispatch attempts.",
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
            "name": "get_rider_tracking",
            "description": (
                "Read-only lookup of assigned rider coordinates, freshness, and dynamic ETA."
            ),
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
            "name": "classify_delay_reason",
            "description": (
                "Determine delay reason from order state, dispatch attempts, and rider freshness."
            ),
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
    authorized_order_id: uuid.UUID | None = None,
) -> dict:
    raw_oid = arguments.get("order_id")
    if not raw_oid:
        return {"error": "order_id is required"}
    try:
        order_id = uuid.UUID(str(raw_oid))
    except ValueError:
        return {"error": "Invalid order_id UUID"}

    # Never allow LLM-supplied order_id to bypass caller's requested order_id or ownership
    if authorized_order_id is not None and order_id != authorized_order_id:
        return {"error": "Access denied: order_id mismatch", "status_code": 403}

    try:
        if tool_name == "get_order_details":
            order = await get_order_for_user(db, order_id, user)
            return {
                "order_id": str(order.id),
                "status": order.status.value,
                "payment_status": order.payment_status,
                "total": order.total_amount_cents,
                "assigned_rider_id": (
                    str(order.assigned_rider_id) if order.assigned_rider_id else None
                ),
            }

        if tool_name == "get_order_timeline":
            order = await get_order_for_user(db, order_id, user)
            return {
                "order_id": str(order.id),
                "status": order.status.value,
                "created_at": order.created_at.isoformat() if order.created_at else None,
                "confirmed_at": order.confirmed_at.isoformat() if order.confirmed_at else None,
                "assigned_at": order.assigned_at.isoformat() if order.assigned_at else None,
                "picked_up_at": order.picked_up_at.isoformat() if order.picked_up_at else None,
                "delivered_at": order.delivered_at.isoformat() if order.delivered_at else None,
                "cancelled_at": order.cancelled_at.isoformat() if order.cancelled_at else None,
                "dispatch_attempts": order.dispatch_attempts,
            }

        if tool_name == "get_rider_tracking":
            await get_order_for_user(db, order_id, user)
            tracking = await get_order_tracking(db, order_id, redis=redis)
            return {
                "order_id": str(tracking.order_id),
                "status": tracking.status.value,
                "assigned_rider_id": (
                    str(tracking.assigned_rider_id) if tracking.assigned_rider_id else None
                ),
                "eta_minutes": tracking.eta_minutes,
                "eta_available": tracking.eta_available,
                "location_status": tracking.location_status,
                "distance_km": tracking.distance_km,
                "rider_lat": tracking.rider_lat,
                "rider_lng": tracking.rider_lng,
            }

        if tool_name == "classify_delay_reason":
            order = await get_order_for_user(db, order_id, user)
            tracking = await get_order_tracking(db, order_id, redis=redis)
            expired_offers = (
                await db.execute(
                    select(func.count(DispatchOffer.id)).where(
                        DispatchOffer.order_id == order.id,
                        DispatchOffer.status == OfferStatus.EXPIRED,
                    )
                )
            ).scalar_one()

            now = datetime.now(UTC)
            reason_code = "on_track"
            explanation = "Order is progressing normally."

            if order.status in (OrderStatus.PLACED, OrderStatus.PAYMENT_PENDING):
                if order.payment_status != "SUCCEEDED":
                    reason_code = "awaiting_payment"
                    explanation = "Payment has not been confirmed yet."
                else:
                    reason_code = "awaiting_restaurant_acceptance"
                    explanation = "Payment is confirmed; waiting for the restaurant to accept."
            elif order.status in (OrderStatus.READY, OrderStatus.DISPATCHING):
                wait_sec = (now - order.confirmed_at).total_seconds() if order.confirmed_at else 0.0
                if expired_offers > 0:
                    reason_code = "offer_timeout_retrying"
                    explanation = (
                        f"Previous rider offer(s) timed out ({expired_offers}); "
                        "re-dispatching to nearest eligible rider."
                    )
                elif order.dispatch_attempts > 0 or wait_sec > 30:
                    reason_code = "no_nearby_rider_yet"
                    explanation = "Waiting for an eligible nearby rider with available capacity."
                else:
                    reason_code = "dispatching_now"
                    explanation = "Order is actively being matched with a nearby rider."
            elif order.status in (OrderStatus.ACCEPTED, OrderStatus.ASSIGNED):
                if tracking.location_status == "stale":
                    reason_code = "rider_location_stale"
                    explanation = "Rider is assigned, but recent GPS location is stale."
                else:
                    reason_code = "rider_en_route_to_restaurant"
                    explanation = "Rider is assigned and heading to the restaurant for pickup."
            elif order.status == OrderStatus.PICKED_UP:
                if tracking.location_status == "stale":
                    reason_code = "rider_location_stale"
                    explanation = "Order is picked up, but rider GPS ping is stale."
                else:
                    reason_code = "in_transit"
                    explanation = "Rider has picked up the order and is en route to delivery."
            elif order.status == OrderStatus.DELIVERED:
                reason_code = "delivered"
                explanation = "Order has already been delivered."
            elif order.status == OrderStatus.CANCELLED:
                reason_code = "cancelled"
                explanation = "Order was cancelled."

            return {
                "order_id": str(order.id),
                "status": order.status.value,
                "reason_code": reason_code,
                "explanation": explanation,
                "expired_offers": int(expired_offers),
                "dispatch_attempts": order.dispatch_attempts,
                "location_status": tracking.location_status,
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
        msg = (
            "Please provide an `order_id` so I can look up your live order details, "
            "tracking ETA, or delay reason."
        )
        return SupportChatResponse(
            reply=msg,
            answer=msg,
            facts={},
            grounded=True,
            mode="deterministic_fallback",
            tool_calls=traces,
        )

    oid = str(payload.order_id)
    details = await _execute_tool(
        "get_order_details", {"order_id": oid}, db, redis, user, payload.order_id
    )
    traces.append(
        ToolCallTrace(tool_name="get_order_details", arguments={"order_id": oid}, result=details)
    )

    if "error" in details:
        msg = f"Unable to access order {oid}: {details['error']}."
        return SupportChatResponse(
            reply=msg,
            answer=msg,
            facts=details,
            grounded=True,
            mode="deterministic_fallback",
            tool_calls=traces,
        )

    tracking = await _execute_tool(
        "get_rider_tracking", {"order_id": oid}, db, redis, user, payload.order_id
    )
    traces.append(
        ToolCallTrace(tool_name="get_rider_tracking", arguments={"order_id": oid}, result=tracking)
    )

    delay = await _execute_tool(
        "classify_delay_reason", {"order_id": oid}, db, redis, user, payload.order_id
    )
    traces.append(
        ToolCallTrace(tool_name="classify_delay_reason", arguments={"order_id": oid}, result=delay)
    )

    facts = {
        "order": details,
        "tracking": tracking,
        "delay": delay,
    }

    if "late" in text or "delay" in text or "why" in text or "slow" in text:
        eta_part = (
            f" Current ETA: {tracking['eta_minutes']} minute(s)."
            if tracking.get("eta_available") and tracking.get("eta_minutes") is not None
            else " Live ETA is currently unavailable because rider GPS is not fresh."
        )
        msg = f"Order {oid} is {details['status']}. {delay['explanation']}{eta_part}"
        return SupportChatResponse(
            reply=msg,
            answer=msg,
            facts=facts,
            grounded=True,
            mode="deterministic_fallback",
            tool_calls=traces,
        )

    eta_str = (
        f"Estimated arrival: {tracking['eta_minutes']} minute(s) ({tracking['distance_km']} km)."
        if tracking.get("eta_available") and tracking.get("eta_minutes") is not None
        else "Live ETA is unavailable (waiting for fresh rider GPS)."
    )
    msg = (
        f"Order {oid} is currently {details['status']} "
        f"(payment: {details['payment_status']}). {eta_str}"
    )
    return SupportChatResponse(
        reply=msg,
        answer=msg,
        facts=facts,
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
    facts: dict = {}
    messages = [
        {
            "role": "system",
            "content": (
                "You are Tomato Live support. You have read-only backend tools. "
                "Always call tools before stating order status, ETA, or delay reasons. "
                "Never invent traffic, restaurant, or rider claims not present in tool output. "
                "Never access orders belonging to another customer."
            ),
        },
        {
            "role": "user",
            "content": (
                f"order_id={payload.order_id}\nquestion={payload.message}"
                if payload.order_id
                else payload.message
            ),
        },
    ]

    provider_mode = (
        "groq_tool_calling" if settings.LLM_PROVIDER.lower() == "groq" else "llm_tool_calling"
    )

    try:
        async with httpx.AsyncClient(timeout=settings.LLM_TIMEOUT_SECONDS) as client:
            for _round in range(settings.LLM_MAX_TOOL_ROUNDS):
                resp = await client.post(
                    settings.LLM_API_URL,
                    headers={"Authorization": f"Bearer {settings.LLM_API_KEY}"},
                    json={
                        "model": settings.LLM_MODEL,
                        "messages": messages,
                        "tools": TOOL_DEFINITIONS,
                        "tool_choice": "auto",
                        "max_tokens": settings.LLM_MAX_TOKENS,
                    },
                )
                resp.raise_for_status()
                data = resp.json()
                choice = data["choices"][0]["message"]
                tool_calls = choice.get("tool_calls") or []
                if not tool_calls:
                    final_text = choice.get("content") or ""
                    auth_status = facts.get("get_order_details", {}).get("status")
                    if auth_status and auth_status not in final_text:
                        final_text = f"{final_text.rstrip()} [Verified status: {auth_status}]"
                    return SupportChatResponse(
                        reply=final_text,
                        answer=final_text,
                        facts=facts,
                        grounded=True,
                        mode=provider_mode,
                        tool_calls=traces,
                    )

                messages.append(choice)
                for tc in tool_calls:
                    fn_name = tc["function"]["name"]
                    fn_args = json.loads(tc["function"]["arguments"] or "{}")
                    result = await _execute_tool(
                        fn_name, fn_args, db, redis, user, authorized_order_id=payload.order_id
                    )
                    facts[fn_name] = result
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

            # Final synthesis round after tool rounds exhausted
            resp_final = await client.post(
                settings.LLM_API_URL,
                headers={"Authorization": f"Bearer {settings.LLM_API_KEY}"},
                json={
                    "model": settings.LLM_MODEL,
                    "messages": messages,
                    "max_tokens": settings.LLM_MAX_TOKENS,
                },
            )
            resp_final.raise_for_status()
            final_text = resp_final.json()["choices"][0]["message"]["content"] or ""
            auth_status = facts.get("get_order_details", {}).get("status")
            if auth_status and auth_status not in final_text:
                final_text = f"{final_text.rstrip()} [Verified status: {auth_status}]"
            return SupportChatResponse(
                reply=final_text,
                answer=final_text,
                facts=facts,
                grounded=True,
                mode=provider_mode,
                tool_calls=traces,
            )
    except Exception:
        return await _deterministic_support(payload, db, redis, user)
