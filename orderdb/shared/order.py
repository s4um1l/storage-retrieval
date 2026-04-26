"""The Order — the single data model that evolves across every chapter.

A food delivery order with fixed-size fields for clean offset arithmetic.
33 bytes per record when serialized via struct.
"""

from dataclasses import dataclass
from enum import IntEnum


class OrderStatus(IntEnum):
    """Order lifecycle states."""
    PLACED = 0
    CONFIRMED = 1
    PREPARING = 2
    OUT_FOR_DELIVERY = 3
    DELIVERED = 4
    CANCELLED = 5


@dataclass(slots=True)
class Order:
    """A food delivery order.

    Fixed-size fields only — no variable-length strings. This is a deliberate
    simplification so chapters can do direct offset arithmetic:
        record_n_offset = n * ORDER_SIZE

    Fields and their wire sizes:
        order_id:       uint64  (8 bytes) — unique order identifier
        customer_id:    uint32  (4 bytes) — who placed it
        restaurant_id:  uint32  (4 bytes) — where it's from
        timestamp:      float64 (8 bytes) — unix epoch when placed
        total_cents:    uint32  (4 bytes) — price in cents (avoids float money)
        status:         uint8   (1 byte)  — OrderStatus enum value
        item_count:     uint16  (2 bytes) — number of items
        delivery_zone:  uint16  (2 bytes) — geographic zone (for sharding)
    Total: 33 bytes
    """
    order_id: int
    customer_id: int
    restaurant_id: int
    timestamp: float
    total_cents: int
    status: OrderStatus
    item_count: int
    delivery_zone: int
