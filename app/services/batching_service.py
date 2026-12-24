from app.config import get_settings
from app.core.eta import haversine_km


def evaluate_batch_feasibility(
    *,
    rider_lat: float,
    rider_lng: float,
    existing_stops: list[dict],
    new_pickup_lat: float,
    new_pickup_lng: float,
    new_dropoff_lat: float,
    new_dropoff_lng: float,
    new_order_id: str,
    avg_speed_kmh: float = 25.0,
) -> tuple[bool, float, list[dict]]:
    """
    Evaluate whether adding a second order to an active rider's route stays within
    configured detour (km) and delay (minutes) thresholds while respecting
    pickup-before-delivery for every order.

    `existing_stops` is a list of
    {"order_id": str, "type": "pickup"|"dropoff", "lat": float, "lng": float}.
    Returns (is_feasible, detour_km, best_route_sequence).
    """
    settings = get_settings()
    speed = max(avg_speed_kmh, 5.0)

    def route_distance(stops: list[dict]) -> float:
        if not stops:
            return 0.0
        total = haversine_km(rider_lat, rider_lng, stops[0]["lat"], stops[0]["lng"])
        for i in range(len(stops) - 1):
            total += haversine_km(
                stops[i]["lat"], stops[i]["lng"], stops[i + 1]["lat"], stops[i + 1]["lng"]
            )
        return total

    base_dist = route_distance(existing_stops)
    p_new = {
        "order_id": new_order_id,
        "type": "pickup",
        "lat": new_pickup_lat,
        "lng": new_pickup_lng,
    }
    d_new = {
        "order_id": new_order_id,
        "type": "dropoff",
        "lat": new_dropoff_lat,
        "lng": new_dropoff_lng,
    }

    # Try all valid insertion positions where pickup precedes dropoff
    best_seq: list[dict] | None = None
    best_dist = float("inf")
    n = len(existing_stops)
    for i in range(n + 1):
        for j in range(i + 1, n + 2):
            candidate = list(existing_stops)
            candidate.insert(i, p_new)
            candidate.insert(j, d_new)
            dist = route_distance(candidate)
            if dist < best_dist:
                best_dist = dist
                best_seq = candidate

    if best_seq is None:
        return (False, 0.0, existing_stops)

    # Detour is extra distance compared to finishing existing route + direct new order
    direct_new = haversine_km(new_pickup_lat, new_pickup_lng, new_dropoff_lat, new_dropoff_lng)
    detour_km = max(0.0, best_dist - (base_dist + direct_new))
    delay_minutes = (detour_km / speed) * 60.0

    feasible = (
        detour_km <= settings.BATCHING_MAX_DETOUR_KM
        and delay_minutes <= settings.BATCHING_MAX_DELAY_MINUTES
    )
    return (feasible, round(detour_km, 3), best_seq if feasible else existing_stops)
