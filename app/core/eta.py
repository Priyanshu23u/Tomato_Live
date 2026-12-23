import math


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in kilometers between two WGS84 coordinates."""
    r = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)

    a = math.sin(d_phi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return r * c


def calculate_dynamic_eta_minutes(
    *,
    order_status: str,
    restaurant_lat: float,
    restaurant_lng: float,
    delivery_lat: float,
    delivery_lng: float,
    prep_time_minutes: int = 10,
    rider_lat: float | None = None,
    rider_lng: float | None = None,
    avg_speed_kmh: float = 25.0,
) -> dict:
    """Compute dynamic ETA in minutes and remaining distance in km."""
    if order_status in ("DELIVERED", "CANCELLED", "FAILED"):
        return {"eta_minutes": 0, "distance_km": 0.0}

    speed = max(avg_speed_kmh, 5.0)
    rest_to_cust = haversine_km(restaurant_lat, restaurant_lng, delivery_lat, delivery_lng)

    if order_status == "PICKED_UP":
        if rider_lat is not None and rider_lng is not None:
            dist = haversine_km(rider_lat, rider_lng, delivery_lat, delivery_lng)
        else:
            dist = rest_to_cust
        travel_min = (dist / speed) * 60.0
        return {
            "eta_minutes": max(1, math.ceil(travel_min)),
            "distance_km": round(dist, 3),
        }

    # Before pickup: rider -> restaurant (if known) + restaurant -> customer + prep buffer
    rider_to_rest = 0.0
    if rider_lat is not None and rider_lng is not None:
        rider_to_rest = haversine_km(rider_lat, rider_lng, restaurant_lat, restaurant_lng)
    total_dist = rider_to_rest + rest_to_cust
    travel_min = (total_dist / speed) * 60.0
    prep_buffer = max(2, prep_time_minutes // 2)
    return {
        "eta_minutes": max(2, math.ceil(travel_min + prep_buffer)),
        "distance_km": round(total_dist, 3),
    }
