import asyncio
import json
import logging
import time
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
from app.models.restaurant import Restaurant
from app.models.rider import Rider
from app.models.user import User
from app.schemas.support import SupportChatRequest, SupportChatResponse, ToolCallTrace
from app.services.order_service import get_order_for_user, get_order_tracking

logger = logging.getLogger("tomato.support")

VALID_TOOL_NAMES = {
    "get_order_details",
    "get_order_timeline",
    "get_rider_tracking",
    "classify_delay_reason",
}

TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "get_order_details",
            "description": (
                "Read-only lookup of order status, payment status, ordered items, "
                "restaurant name, total amount in INR, delivery address, and assigned rider."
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
                "Read-only lookup of assigned rider name, live coordinates, GPS freshness, "
                "distance, and dynamic ETA."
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
                "Determine authoritative delay classification from order state, timeline, "
                "dispatch attempts, and rider GPS freshness."
            ),
            "parameters": {
                "type": "object",
                "properties": {"order_id": {"type": "string"}},
                "required": ["order_id"],
            },
        },
    },
]

SYSTEM_PROMPT = (
    "You are Tomato Assistant, a friendly, concise, and professional food delivery "
    "customer support assistant for Tomato Live.\n\n"
    "Rules you MUST follow:\n"
    "1. Always call the relevant read-only backend tools before answering any question "
    "about an order, status, food items, payment, delivery partner, ETA, or delay.\n"
    "2. Answer ONLY the user's specific question in a natural, conversational tone. "
    "Do NOT dump every detail if they only asked one question.\n"
    "3. Never repeat long order UUIDs unless the user explicitly asks for the order ID.\n"
    "4. Translate technical statuses into customer-friendly language:\n"
    '   - PLACED -> "Your order has been placed."\n'
    '   - ACCEPTED -> "The restaurant has accepted your order."\n'
    '   - READY -> "Your food is ready for pickup."\n'
    '   - PICKED_UP -> "Your delivery partner has collected your food."\n'
    '   - DELIVERED -> "Your order has been delivered."\n'
    '   - CANCELLED -> "Your order has been cancelled."\n'
    '   - Payment SUCCEEDED -> "received successfully"\n'
    '   - Payment PENDING -> "still pending"\n'
    "5. Use total_inr (formatted as ₹<amount>) when mentioning prices, and list actual "
    "ordered items, restaurant_name, and rider_name only when present in tool output.\n"
    "6. Never invent traffic conditions, weather, road closures, restaurant issues, or "
    "ETAs when tracking data is unavailable or stale. Stale GPS alone does not prove "
    "an order is late.\n"
    "7. Understand minor spelling and grammatical mistakes gracefully.\n"
    "8. Never access or discuss orders belonging to another customer."
)


def _format_inr(total_cents: int | None) -> str:
    if total_cents is None:
        return "unavailable"
    rupees = total_cents / 100.0
    if rupees.is_integer():
        return f"₹{int(rupees)}"
    return f"₹{rupees:.2f}"


def _format_items_list(items: list | None) -> str:
    if not items:
        return ""
    parts: list[str] = []
    for item in items:
        if isinstance(item, dict):
            qty = item.get("quantity", 1)
            name = item.get("name", "item")
            parts.append(f"{qty}x {name}")
    return ", ".join(parts)


async def _execute_tool(
    tool_name: str,
    arguments: dict,
    db: AsyncSession,
    redis: Redis,
    user: User,
    authorized_order_id: uuid.UUID | None = None,
) -> dict:
    if tool_name not in VALID_TOOL_NAMES:
        return {"error": f"Unknown tool {tool_name}"}

    raw_oid = arguments.get("order_id") or (
        str(authorized_order_id) if authorized_order_id else None
    )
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
            rest_name = (
                await db.execute(
                    select(Restaurant.name).where(Restaurant.id == order.restaurant_id)
                )
            ).scalar_one_or_none()
            rider_name = None
            if order.assigned_rider_id is not None:
                rider_name = (
                    await db.execute(select(Rider.name).where(Rider.id == order.assigned_rider_id))
                ).scalar_one_or_none()
            return {
                "order_id": str(order.id),
                "status": order.status.value,
                "payment_status": order.payment_status,
                "total": order.total_amount_cents,
                "total_inr": round(order.total_amount_cents / 100.0, 2),
                "items": order.items_json or [],
                "restaurant_name": rest_name,
                "delivery_address": order.delivery_address,
                "assigned_rider_id": (
                    str(order.assigned_rider_id) if order.assigned_rider_id else None
                ),
                "rider_name": rider_name,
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
            order = await get_order_for_user(db, order_id, user)
            tracking = await get_order_tracking(db, order_id, redis=redis)
            rider_name = None
            if tracking.assigned_rider_id is not None:
                rider_name = (
                    await db.execute(
                        select(Rider.name).where(Rider.id == tracking.assigned_rider_id)
                    )
                ).scalar_one_or_none()
            return {
                "order_id": str(tracking.order_id),
                "status": tracking.status.value,
                "assigned_rider_id": (
                    str(tracking.assigned_rider_id) if tracking.assigned_rider_id else None
                ),
                "rider_name": rider_name,
                "eta_minutes": tracking.eta_minutes,
                "eta_available": tracking.eta_available,
                "location_status": tracking.location_status,
                "distance_km": tracking.distance_km,
                "rider_lat": tracking.rider_lat,
                "rider_lng": tracking.rider_lng,
                "picked_up_at": order.picked_up_at.isoformat() if order.picked_up_at else None,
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
            reason_code = "no_confirmed_delay"
            explanation = "Your order is progressing normally."

            if order.status in (OrderStatus.PLACED, OrderStatus.PAYMENT_PENDING):
                if order.payment_status not in ("SUCCEEDED", "PAID"):
                    reason_code = "awaiting_payment"
                    explanation = "Payment has not been completed yet."
                else:
                    reason_code = "awaiting_restaurant_acceptance"
                    explanation = "Payment is received; waiting for the restaurant to accept."
            elif order.status == OrderStatus.ACCEPTED:
                prep_wait = (now - order.created_at).total_seconds() if order.created_at else 0.0
                if prep_wait > 900:
                    reason_code = "restaurant_preparation_delay"
                    explanation = "The restaurant is taking longer than usual to prepare your food."
                else:
                    reason_code = "preparing_food"
                    explanation = "The restaurant has accepted your order and is preparing it."
            elif order.status in (OrderStatus.READY, OrderStatus.DISPATCHING):
                wait_sec = (now - order.confirmed_at).total_seconds() if order.confirmed_at else 0.0
                if order.assigned_rider_id is not None:
                    if tracking.location_status == "stale":
                        reason_code = "rider_offline_or_stale_gps"
                        explanation = (
                            "A delivery partner is assigned, but their latest GPS update is "
                            "unavailable."
                        )
                    elif wait_sec > 600:
                        reason_code = "rider_pickup_delay"
                        explanation = (
                            "Your delivery partner is assigned and heading to pick up your food."
                        )
                    else:
                        reason_code = "no_confirmed_delay"
                        explanation = (
                            "Your food is ready and a delivery partner is on the way for pickup."
                        )
                elif expired_offers > 0:
                    reason_code = "rider_assignment_delay"
                    explanation = (
                        f"Previous rider offer(s) timed out ({expired_offers}); "
                        "we are matching another nearby delivery partner."
                    )
                elif order.dispatch_attempts > 0 or wait_sec > 30:
                    reason_code = "rider_assignment_delay"
                    explanation = "We are waiting for a nearby delivery partner to accept."
                else:
                    reason_code = "no_confirmed_delay"
                    explanation = "Your food is ready and we are assigning a delivery partner."
            elif order.status == OrderStatus.ASSIGNED:
                if tracking.location_status == "stale":
                    reason_code = "rider_offline_or_stale_gps"
                    explanation = (
                        "A delivery partner is assigned, but their latest GPS update "
                        "is unavailable."
                    )
                else:
                    reason_code = "no_confirmed_delay"
                    explanation = "Your delivery partner is heading to the restaurant for pickup."
            elif order.status == OrderStatus.PICKED_UP:
                transit_sec = (
                    (now - order.picked_up_at).total_seconds() if order.picked_up_at else 0.0
                )
                if tracking.location_status == "stale":
                    reason_code = "insufficient_tracking_information"
                    explanation = (
                        "Your delivery partner's latest GPS update is currently unavailable, so I "
                        "cannot confirm a delay or live arrival time yet."
                    )
                elif transit_sec > 1800:
                    reason_code = "delivery_travel_delay"
                    explanation = "Your delivery partner is on the way; travel is taking longer."
                else:
                    reason_code = "no_confirmed_delay"
                    explanation = "Your delivery partner has picked up your food and is on the way."
            elif order.status == OrderStatus.DELIVERED:
                reason_code = "delivered"
                explanation = "Your order has already been delivered."
            elif order.status == OrderStatus.CANCELLED:
                reason_code = "cancelled"
                explanation = "Your order was cancelled."
            elif order.status == OrderStatus.FAILED:
                reason_code = "rider_assignment_delay"
                explanation = "No nearby delivery partner was available during dispatch."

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


def _friendly_status(status: str) -> str:
    return {
        "PLACED": "Your order has been placed.",
        "PAYMENT_PENDING": "Your order has been placed and is awaiting payment.",
        "ACCEPTED": "The restaurant has accepted your order.",
        "CONFIRMED": "The restaurant has accepted your order.",
        "READY": "Your food is ready for pickup.",
        "DISPATCHING": "Your food is ready and we are assigning a delivery partner.",
        "ASSIGNED": "A delivery partner has been assigned to your order.",
        "PICKED_UP": "Your delivery partner has collected your food.",
        "DELIVERED": "Your order has been delivered.",
        "CANCELLED": "Your order has been cancelled.",
        "FAILED": "Dispatch could not find an available delivery partner.",
    }.get(status, f"Your order is currently {status}.")


def _build_intent_reply(text: str, details: dict, tracking: dict, delay: dict) -> str:
    status = details.get("status", "")
    payment = details.get("payment_status", "")
    rider_name = details.get("rider_name") or tracking.get("rider_name")
    rest_name = details.get("restaurant_name")
    items_str = _format_items_list(details.get("items"))
    total_str = _format_inr(details.get("total"))
    eta_ok = tracking.get("eta_available") and tracking.get("eta_minutes") is not None
    eta_min = tracking.get("eta_minutes")

    if any(k in text for k in ("late", "delay", "why", "slow", "stuck", "long")):
        if eta_ok:
            return f"{delay['explanation']} Estimated arrival is about {eta_min} minute(s)."
        return delay["explanation"]

    if any(k in text for k in ("picked up", "pickup", "pick up", "collected", "collect")):
        if status == "PICKED_UP":
            who = f" ({rider_name})" if rider_name else ""
            if eta_ok:
                return (
                    f"Yes! Your delivery partner{who} has collected your food and should arrive "
                    f"in about {eta_min} minute(s)."
                )
            return f"Yes! Your delivery partner{who} has collected your food from the restaurant."
        if status == "DELIVERED":
            return "Yes, your food was picked up and has already been delivered."
        if status == "READY":
            return "Not yet — your food is ready at the restaurant and waiting for pickup."
        if status == "CANCELLED":
            return "No, this order was cancelled before pickup."
        return f"Not yet. {_friendly_status(status)}"

    if any(k in text for k in ("delivered", "deliverd", "reached", "dropped")):
        if status == "DELIVERED":
            return "Yes! Your order has been delivered."
        if status == "CANCELLED":
            return "No, this order was cancelled."
        if status == "PICKED_UP":
            if eta_ok:
                return (
                    "Not yet — your delivery partner is on the way "
                    f"(about {eta_min} minute(s) away)."
                )
            return "Not yet — your delivery partner has picked up your food and is on the way."
        return f"Not yet. {_friendly_status(status)}"

    if any(k in text for k in ("eta", "when", "arrive", "arrival", "time", "how long")):
        if status == "DELIVERED":
            return "Your order has already been delivered."
        if status == "CANCELLED":
            return "This order has been cancelled, so there is no upcoming delivery."
        if eta_ok:
            return f"{_friendly_status(status)} Estimated arrival is about {eta_min} minute(s)."
        return (
            f"{_friendly_status(status)} I cannot calculate a reliable arrival time until "
            "a fresh location update is received from your delivery partner."
        )

    if any(k in text for k in ("who", "rider", "driver", "partner", "delivering")):
        if rider_name:
            return f"Your delivery partner is {rider_name}. {_friendly_status(status)}"
        if details.get("assigned_rider_id"):
            return f"A delivery partner has been assigned to your order. {_friendly_status(status)}"
        return f"No delivery partner has been assigned yet. {_friendly_status(status)}"

    if any(k in text for k in ("payment", "paid", "pay", "succeed", "refund")):
        if payment in ("SUCCEEDED", "PAID"):
            return f"Yes, your payment of {total_str} has been received successfully."
        if payment == "PENDING":
            return f"Your payment of {total_str} is still pending."
        return f"Your current payment status is {payment.lower()} for {total_str}."

    if any(
        k in text
        for k in (
            "what did i order",
            "items",
            "food",
            "menu",
            "ordered",
            "restaurant",
            "total",
            "bill",
            "price",
            "cost",
            "amount",
        )
    ):
        parts: list[str] = []
        if items_str:
            parts.append(f"You ordered {items_str}")
        else:
            parts.append("Your order is recorded")
        if rest_name:
            parts.append(f"from {rest_name}")
        summary = " ".join(parts) + f" for {total_str}."
        return f"{summary} {_friendly_status(status)}"

    if "cancel" in text:
        if status == "CANCELLED":
            return "Yes, your order has been cancelled."
        return f"Your order has not been cancelled. {_friendly_status(status)}"

    # Default location / status question ("Where is my order?", etc.)
    if status == "PICKED_UP":
        if eta_ok:
            return (
                f"Your delivery partner has picked up your food and is about "
                f"{eta_min} minute(s) away."
            )
        return (
            "Your delivery partner has picked up your food. Their latest location is "
            "currently unavailable, so I cannot provide a live location or ETA yet."
        )
    if eta_ok:
        return f"{_friendly_status(status)} Estimated arrival is about {eta_min} minute(s)."
    return _friendly_status(status)


async def _deterministic_support(
    payload: SupportChatRequest,
    db: AsyncSession,
    redis: Redis,
    user: User,
    fallback_reason: str | None = None,
    started_at: float | None = None,
) -> SupportChatResponse:
    traces: list[ToolCallTrace] = []
    text = payload.message.lower()

    if payload.order_id is None:
        msg = (
            "Please select or paste an order ID so I can check your live order status, "
            "items, payment, or delivery updates."
        )
        latency = round((time.perf_counter() - started_at) * 1000, 1) if started_at else None
        return SupportChatResponse(
            reply=msg,
            answer=msg,
            facts={},
            grounded=True,
            mode="deterministic_fallback",
            provider="deterministic",
            model=None,
            fallback_reason=fallback_reason,
            rounds=0,
            latency_ms=latency,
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
        latency = round((time.perf_counter() - started_at) * 1000, 1) if started_at else None
        return SupportChatResponse(
            reply=msg,
            answer=msg,
            facts=details,
            grounded=True,
            mode="deterministic_fallback",
            provider="deterministic",
            model=None,
            fallback_reason=fallback_reason,
            rounds=0,
            latency_ms=latency,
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
    msg = _build_intent_reply(text, details, tracking, delay)
    latency = round((time.perf_counter() - started_at) * 1000, 1) if started_at else None
    return SupportChatResponse(
        reply=msg,
        answer=msg,
        facts=facts,
        grounded=True,
        mode="deterministic_fallback",
        provider="deterministic",
        model=None,
        fallback_reason=fallback_reason,
        rounds=0,
        latency_ms=latency,
        tool_calls=traces,
    )


def _model_payload(
    model: str,
    messages: list[dict],
    max_tokens: int,
    reasoning_effort: str,
    include_tools: bool = True,
) -> dict:
    body: dict = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
    }
    if include_tools:
        body["tools"] = TOOL_DEFINITIONS
        body["tool_choice"] = "auto"
    if "gpt-oss" in model and reasoning_effort:
        body["reasoning_effort"] = reasoning_effort
    return body


async def _post_with_retries(
    client: httpx.AsyncClient,
    url: str,
    api_key: str,
    body: dict,
) -> httpx.Response:
    headers = {"Authorization": f"Bearer {api_key}"}
    resp = await client.post(url, headers=headers, json=body)
    code = getattr(resp, "status_code", 200)
    if code == 429:
        retry_after = getattr(resp, "headers", {}).get("retry-after")
        if retry_after and retry_after.isdigit() and 0 < int(retry_after) <= 3:
            await asyncio.sleep(int(retry_after))
            resp = await client.post(url, headers=headers, json=body)
    elif code >= 500:
        await asyncio.sleep(0.8)
        resp = await client.post(url, headers=headers, json=body)
    return resp


async def handle_support_chat(
    payload: SupportChatRequest,
    db: AsyncSession,
    redis: Redis,
    user: User,
) -> SupportChatResponse:
    started_at = time.perf_counter()
    settings = get_settings()
    key_configured = bool(settings.LLM_API_KEY)

    if not key_configured or not settings.LLM_API_URL:
        logger.info(
            "support_chat provider=%s key_configured=%s mode=deterministic_fallback "
            "reason=missing_api_key",
            settings.LLM_PROVIDER,
            key_configured,
        )
        return await _deterministic_support(
            payload, db, redis, user, fallback_reason="missing_api_key", started_at=started_at
        )

    # Enforce ownership early if order_id is provided so unauthorized requests never reach the LLM
    if payload.order_id is not None:
        try:
            await get_order_for_user(db, payload.order_id, user)
        except AppError as exc:
            return await _deterministic_support(
                payload,
                db,
                redis,
                user,
                fallback_reason=f"order_access_denied:{exc.status_code}",
                started_at=started_at,
            )

    candidate_models = [settings.LLM_MODEL] + [
        m.strip()
        for m in settings.LLM_FALLBACK_MODELS.split(",")
        if m.strip() and m.strip() != settings.LLM_MODEL
    ]

    base_messages: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]
    for item in payload.history[-6:]:
        base_messages.append({"role": item.role, "content": item.content})
    base_messages.append(
        {
            "role": "user",
            "content": (
                f"order_id={payload.order_id}\nquestion={payload.message}"
                if payload.order_id
                else payload.message
            ),
        }
    )

    provider_mode = (
        "groq_tool_calling" if settings.LLM_PROVIDER.lower() == "groq" else "llm_tool_calling"
    )
    last_reason = "unknown_error"

    try:
        async with httpx.AsyncClient(timeout=settings.LLM_TIMEOUT_SECONDS) as client:
            for model_name in candidate_models:
                messages = list(base_messages)
                traces: list[ToolCallTrace] = []
                facts: dict = {}
                rounds = 0
                switch_model = False

                for _round in range(settings.LLM_MAX_TOOL_ROUNDS):
                    rounds += 1
                    resp = await _post_with_retries(
                        client,
                        settings.LLM_API_URL,
                        settings.LLM_API_KEY,
                        _model_payload(
                            model_name,
                            messages,
                            settings.LLM_MAX_TOKENS,
                            settings.LLM_REASONING_EFFORT,
                            include_tools=True,
                        ),
                    )
                    status_code = getattr(resp, "status_code", 200)
                    if status_code in (401, 403):
                        last_reason = f"auth_error_{status_code}"
                        logger.warning(
                            "support_chat provider=%s model=%s key_configured=%s "
                            "http_status=%s fallback=%s",
                            settings.LLM_PROVIDER,
                            model_name,
                            key_configured,
                            status_code,
                            last_reason,
                        )
                        return await _deterministic_support(
                            payload,
                            db,
                            redis,
                            user,
                            fallback_reason=last_reason,
                            started_at=started_at,
                        )
                    if status_code in (404, 429) or status_code >= 500:
                        last_reason = f"http_{status_code}"
                        logger.warning(
                            "support_chat provider=%s model=%s key_configured=%s "
                            "http_status=%s switching_model=true",
                            settings.LLM_PROVIDER,
                            model_name,
                            key_configured,
                            status_code,
                        )
                        switch_model = True
                        break
                    resp.raise_for_status()

                    data = resp.json()
                    choice = data["choices"][0]["message"]
                    tool_calls = choice.get("tool_calls") or []
                    if not tool_calls:
                        final_text = (choice.get("content") or "").strip()
                        if not final_text:
                            last_reason = "empty_model_response"
                            switch_model = True
                            break
                        latency = round((time.perf_counter() - started_at) * 1000, 1)
                        logger.info(
                            "support_chat provider=%s model=%s key_configured=%s "
                            "http_status=%s tools=%s rounds=%s latency_ms=%s mode=%s",
                            settings.LLM_PROVIDER,
                            model_name,
                            key_configured,
                            status_code,
                            [t.tool_name for t in traces],
                            rounds,
                            latency,
                            provider_mode,
                        )
                        return SupportChatResponse(
                            reply=final_text,
                            answer=final_text,
                            facts=facts,
                            grounded=True,
                            mode=provider_mode,
                            provider=settings.LLM_PROVIDER,
                            model=model_name,
                            rounds=rounds,
                            latency_ms=latency,
                            tool_calls=traces,
                        )

                    messages.append(
                        {
                            "role": "assistant",
                            "content": choice.get("content") or "",
                            "tool_calls": tool_calls,
                        }
                    )
                    for tc in tool_calls:
                        fn_name = tc.get("function", {}).get("name", "")
                        raw_args = tc.get("function", {}).get("arguments") or "{}"
                        try:
                            fn_args = json.loads(raw_args)
                            if not isinstance(fn_args, dict):
                                fn_args = {}
                        except json.JSONDecodeError:
                            fn_args = {}
                        result = await _execute_tool(
                            fn_name,
                            fn_args,
                            db,
                            redis,
                            user,
                            authorized_order_id=payload.order_id,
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

                if switch_model:
                    continue

                # Final synthesis round after tool rounds exhausted
                rounds += 1
                resp_final = await _post_with_retries(
                    client,
                    settings.LLM_API_URL,
                    settings.LLM_API_KEY,
                    _model_payload(
                        model_name,
                        messages,
                        settings.LLM_MAX_TOKENS,
                        settings.LLM_REASONING_EFFORT,
                        include_tools=False,
                    ),
                )
                final_code = getattr(resp_final, "status_code", 200)
                if final_code >= 400:
                    last_reason = f"http_{final_code}"
                    continue

                final_text = (
                    resp_final.json()["choices"][0]["message"].get("content") or ""
                ).strip()
                if not final_text:
                    last_reason = "empty_model_response"
                    continue

                latency = round((time.perf_counter() - started_at) * 1000, 1)
                logger.info(
                    "support_chat provider=%s model=%s key_configured=%s "
                    "http_status=%s tools=%s rounds=%s latency_ms=%s mode=%s",
                    settings.LLM_PROVIDER,
                    model_name,
                    key_configured,
                    final_code,
                    [t.tool_name for t in traces],
                    rounds,
                    latency,
                    provider_mode,
                )
                return SupportChatResponse(
                    reply=final_text,
                    answer=final_text,
                    facts=facts,
                    grounded=True,
                    mode=provider_mode,
                    provider=settings.LLM_PROVIDER,
                    model=model_name,
                    rounds=rounds,
                    latency_ms=latency,
                    tool_calls=traces,
                )
    except httpx.TimeoutException:
        last_reason = "http_timeout"
    except httpx.HTTPStatusError as exc:
        last_reason = f"http_{exc.response.status_code}"
    except Exception as exc:
        last_reason = f"error:{type(exc).__name__}"

    logger.warning(
        "support_chat provider=%s model=%s key_configured=%s mode=deterministic_fallback reason=%s",
        settings.LLM_PROVIDER,
        settings.LLM_MODEL,
        key_configured,
        last_reason,
    )
    return await _deterministic_support(
        payload, db, redis, user, fallback_reason=last_reason, started_at=started_at
    )
