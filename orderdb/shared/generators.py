"""Deterministic test data generation for OrderDB.

Uses seeded Random for reproducibility — every chapter generates the same
dataset for the same seed, making benchmarks comparable.

Distributions are realistic:
- Restaurant popularity follows Zipf (a few chains get most orders)
- Order times cluster around lunch (12-1pm) and dinner (7-9pm) rushes
- Delivery zones skew toward urban areas (lower zone numbers)
"""

import math
import random
from collections.abc import Iterator

from orderdb.shared.order import Order, OrderStatus

# Constants for realistic generation
NUM_RESTAURANTS = 500
NUM_CUSTOMERS = 50_000
NUM_ZONES = 64
BASE_TIMESTAMP = 1700000000.0  # ~Nov 2023


_zipf_cdf_cache: dict[tuple[int, float], list[float]] = {}


def _zipf_cdf(n: int, s: float) -> list[float]:
    """Build and cache the CDF for Zipf(n, s)."""
    key = (n, s)
    if key not in _zipf_cdf_cache:
        weights = [1.0 / math.pow(k, s) for k in range(1, n + 1)]
        total = sum(weights)
        cdf = []
        cumulative = 0.0
        for w in weights:
            cumulative += w / total
            cdf.append(cumulative)
        _zipf_cdf_cache[key] = cdf
    return _zipf_cdf_cache[key]


def _zipf_sample(rng: random.Random, n: int, s: float = 1.2) -> int:
    """Sample from Zipf distribution over [1, n] with exponent s.

    Rank k has probability proportional to 1/k^s. Uses cached CDF + bisect.
    """
    import bisect
    cdf = _zipf_cdf(n, s)
    return bisect.bisect_left(cdf, rng.random()) + 1


def _rush_hour_timestamp(rng: random.Random, day_offset: int) -> float:
    """Generate a timestamp clustered around lunch or dinner rush."""
    day_start = BASE_TIMESTAMP + day_offset * 86400

    if rng.random() < 0.4:
        # Lunch rush: 11:30am-1:30pm (gaussian centered at 12:30)
        hour = rng.gauss(12.5, 0.5)
    elif rng.random() < 0.7:
        # Dinner rush: 6:30pm-9:30pm (gaussian centered at 8pm)
        hour = rng.gauss(20.0, 0.75)
    else:
        # Off-peak: uniform over remaining hours (8am-11pm)
        hour = rng.uniform(8.0, 23.0)

    hour = max(0.0, min(23.99, hour))
    return day_start + hour * 3600


def generate_orders(n: int, seed: int = 42) -> list[Order]:
    """Generate n orders with deterministic, realistic distributions."""
    return list(generate_order_stream(n, seed))


def generate_order_stream(n: int, seed: int = 42) -> Iterator[Order]:
    """Yield n orders one at a time. Memory-efficient for large datasets."""
    rng = random.Random(seed)
    days = max(1, n // 500)  # spread across enough days

    for i in range(n):
        day = rng.randint(0, days - 1)
        yield Order(
            order_id=i + 1,
            customer_id=rng.randint(1, NUM_CUSTOMERS),
            restaurant_id=_zipf_sample(rng, NUM_RESTAURANTS),
            timestamp=_rush_hour_timestamp(rng, day),
            total_cents=max(299, int(rng.gauss(1500, 600))),
            status=rng.choice(list(OrderStatus)),
            item_count=max(1, int(rng.gauss(3, 1.5))),
            delivery_zone=min(NUM_ZONES, max(1, int(rng.gauss(8, 12)))),
        )
