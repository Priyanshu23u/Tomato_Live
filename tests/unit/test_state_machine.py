from app.models.order import VALID_ORDER_TRANSITIONS, OrderStatus


def test_valid_order_transitions():
    assert OrderStatus.CONFIRMED in VALID_ORDER_TRANSITIONS[OrderStatus.PAYMENT_PENDING]
    assert OrderStatus.ASSIGNED in VALID_ORDER_TRANSITIONS[OrderStatus.DISPATCHING]
    assert OrderStatus.PICKED_UP in VALID_ORDER_TRANSITIONS[OrderStatus.ASSIGNED]
    assert OrderStatus.DELIVERED in VALID_ORDER_TRANSITIONS[OrderStatus.PICKED_UP]
    assert VALID_ORDER_TRANSITIONS[OrderStatus.DELIVERED] == set()
    assert VALID_ORDER_TRANSITIONS[OrderStatus.CANCELLED] == set()
