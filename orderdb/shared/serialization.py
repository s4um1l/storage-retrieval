"""Binary serialization for Order using struct.

Format: big-endian, 33 bytes per record.
    Q  order_id       (8 bytes, uint64)
    I  customer_id    (4 bytes, uint32)
    I  restaurant_id  (4 bytes, uint32)
    d  timestamp      (8 bytes, float64)
    I  total_cents    (4 bytes, uint32)
    B  status         (1 byte,  uint8)
    H  item_count     (2 bytes, uint16)
    H  delivery_zone  (2 bytes, uint16)
"""

import struct
from orderdb.shared.order import Order, OrderStatus

ORDER_FORMAT = ">QIIdIBHH"
ORDER_SIZE = struct.calcsize(ORDER_FORMAT)  # 33 bytes

_packer = struct.Struct(ORDER_FORMAT)


def serialize_order(order: Order) -> bytes:
    """Serialize an Order to exactly ORDER_SIZE bytes."""
    return _packer.pack(
        order.order_id,
        order.customer_id,
        order.restaurant_id,
        order.timestamp,
        order.total_cents,
        int(order.status),
        order.item_count,
        order.delivery_zone,
    )


def deserialize_order(data: bytes) -> Order:
    """Deserialize ORDER_SIZE bytes into an Order."""
    (
        order_id,
        customer_id,
        restaurant_id,
        timestamp,
        total_cents,
        status,
        item_count,
        delivery_zone,
    ) = _packer.unpack(data)
    return Order(
        order_id=order_id,
        customer_id=customer_id,
        restaurant_id=restaurant_id,
        timestamp=timestamp,
        total_cents=total_cents,
        status=OrderStatus(status),
        item_count=item_count,
        delivery_zone=delivery_zone,
    )
