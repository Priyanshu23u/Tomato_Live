from app.core.eta import calculate_dynamic_eta_minutes, haversine_km


def test_haversine_zero_distance():
    assert haversine_km(12.9716, 77.5946, 12.9716, 77.5946) == 0.0


def test_haversine_known_distance():
    # ~111 km per degree of latitude
    dist = haversine_km(12.0, 77.0, 13.0, 77.0)
    assert 110.0 < dist < 112.5


def test_dynamic_eta_delivered_is_zero():
    res = calculate_dynamic_eta_minutes(
        order_status="DELIVERED",
        restaurant_lat=12.97,
        restaurant_lng=77.59,
        delivery_lat=12.98,
        delivery_lng=77.60,
    )
    assert res["eta_minutes"] == 0
    assert res["distance_km"] == 0.0


def test_dynamic_eta_picked_up_uses_rider_location():
    res = calculate_dynamic_eta_minutes(
        order_status="PICKED_UP",
        restaurant_lat=12.97,
        restaurant_lng=77.59,
        delivery_lat=12.98,
        delivery_lng=77.60,
        rider_lat=12.979,
        rider_lng=77.599,
    )
    assert res["eta_minutes"] >= 1
    assert res["distance_km"] < 0.5
