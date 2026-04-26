"""Performance measurement utilities."""

import time
from contextlib import contextmanager
from collections.abc import Iterator
from dataclasses import dataclass


@dataclass
class TimingResult:
    """Result of a timed operation."""
    label: str
    elapsed_s: float
    count: int = 1

    @property
    def per_op_us(self) -> float:
        """Microseconds per operation."""
        if self.count == 0:
            return 0.0
        return (self.elapsed_s / self.count) * 1_000_000

    @property
    def ops_per_sec(self) -> float:
        """Operations per second."""
        if self.elapsed_s == 0:
            return float("inf")
        return self.count / self.elapsed_s

    def __str__(self) -> str:
        if self.count > 1:
            return (
                f"{self.label}: {self.elapsed_s:.4f}s total, "
                f"{self.per_op_us:.1f}μs/op, "
                f"{self.ops_per_sec:,.0f} ops/sec "
                f"({self.count:,} ops)"
            )
        return f"{self.label}: {self.elapsed_s:.4f}s"


@contextmanager
def timed(label: str, count: int = 1) -> Iterator[TimingResult]:
    """Context manager that measures wall-clock time.

    Usage:
        with timed("insert 10k orders", count=10_000) as t:
            for order in orders:
                store.append(order)
        print(t)  # "insert 10k orders: 0.0234s total, 2.3μs/op, 427,350 ops/sec"
    """
    result = TimingResult(label=label, elapsed_s=0.0, count=count)
    start = time.perf_counter()
    try:
        yield result
    finally:
        result.elapsed_s = time.perf_counter() - start
