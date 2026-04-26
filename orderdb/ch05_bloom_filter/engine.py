"""Bloom Filter: space-efficient probabilistic membership test.

A Bloom filter answers: "Is this key in the set?"
- "Definitely not" → correct 100% of the time
- "Maybe yes" → correct most of the time (false positive rate = p)

How it works:
1. A bit array of m bits, all initially 0
2. k independent hash functions, each mapping a key to a bit position
3. To ADD a key: compute k hash positions, set those bits to 1
4. To QUERY a key: compute k hash positions, check if ALL are 1
   - If any bit is 0: definitely not in the set
   - If all bits are 1: probably in the set (but could be false positive)

We use double hashing to generate k hash functions from two base hashes:
    h_i(key) = (h1(key) + i * h2(key)) mod m

This is as good as k independent hashes (Kirsch & Mitzenmacher, 2006).
"""

import hashlib
import math
import struct


class BloomFilter:
    """Space-efficient probabilistic set membership test.

    Given n expected items and desired false positive rate p:
        m = -n * ln(p) / (ln(2))^2     (optimal bit array size)
        k = (m/n) * ln(2)               (optimal number of hash functions)

    Memory usage: m/8 bytes. For 1M keys at 1% false positive rate:
        m = 9,585,059 bits = ~1.14 MB
        k = 7 hash functions
    """

    def __init__(self, expected_items: int, false_positive_rate: float = 0.01):
        self.expected_items = expected_items
        self.target_fp_rate = false_positive_rate

        # Calculate optimal parameters
        self.num_bits = self._optimal_num_bits(expected_items, false_positive_rate)
        self.num_hashes = self._optimal_num_hashes(self.num_bits, expected_items)

        # Bit array (using bytearray for efficient storage)
        self._bits = bytearray(math.ceil(self.num_bits / 8))
        self._count = 0

    @staticmethod
    def _optimal_num_bits(n: int, p: float) -> int:
        """m = -n * ln(p) / (ln(2))^2"""
        if n <= 0:
            return 64
        m = -n * math.log(p) / (math.log(2) ** 2)
        return max(64, int(math.ceil(m)))

    @staticmethod
    def _optimal_num_hashes(m: int, n: int) -> int:
        """k = (m/n) * ln(2)"""
        if n <= 0:
            return 1
        k = (m / n) * math.log(2)
        return max(1, int(round(k)))

    def _hash_positions(self, key: int) -> list[int]:
        """Generate k bit positions using double hashing.

        h1 and h2 are derived from MD5 (not cryptographic security —
        just good distribution). Then:
            position_i = (h1 + i * h2) mod num_bits
        """
        key_bytes = struct.pack(">Q", key)
        digest = hashlib.md5(key_bytes).digest()  # noqa: S324

        h1 = int.from_bytes(digest[:8], "big")
        h2 = int.from_bytes(digest[8:], "big")

        # Ensure h2 is odd (so it's coprime with num_bits for better distribution)
        h2 = h2 | 1

        return [(h1 + i * h2) % self.num_bits for i in range(self.num_hashes)]

    def add(self, key: int) -> None:
        """Add a key to the filter by setting k bits."""
        for pos in self._hash_positions(key):
            byte_idx = pos // 8
            bit_idx = pos % 8
            self._bits[byte_idx] |= (1 << bit_idx)
        self._count += 1

    def might_contain(self, key: int) -> bool:
        """Check if a key might be in the set.

        Returns False → definitely not in the set (never wrong)
        Returns True  → probably in the set (sometimes wrong)
        """
        for pos in self._hash_positions(key):
            byte_idx = pos // 8
            bit_idx = pos % 8
            if not (self._bits[byte_idx] & (1 << bit_idx)):
                return False
        return True

    @property
    def count(self) -> int:
        """Number of items added."""
        return self._count

    @property
    def memory_bytes(self) -> int:
        """Memory used by the bit array."""
        return len(self._bits)

    @property
    def bits_per_key(self) -> float:
        """Bits used per key added."""
        if self._count == 0:
            return 0.0
        return self.num_bits / self._count

    def theoretical_fp_rate(self) -> float:
        """Theoretical false positive rate given current fill.

        p = (1 - e^(-k*n/m))^k
        """
        if self._count == 0:
            return 0.0
        exponent = -self.num_hashes * self._count / self.num_bits
        return (1 - math.exp(exponent)) ** self.num_hashes

    def measured_fill_ratio(self) -> float:
        """Fraction of bits that are set to 1."""
        set_bits = sum(bin(byte).count("1") for byte in self._bits)
        return set_bits / self.num_bits

    def serialize(self) -> bytes:
        """Serialize to bytes for storage (e.g., in SSTable footer).

        Format: [num_bits: 4B][num_hashes: 1B][bit_array: ceil(num_bits/8) B]
        """
        header = struct.pack(">IB", self.num_bits, self.num_hashes)
        return header + bytes(self._bits)

    @classmethod
    def deserialize(cls, data: bytes) -> "BloomFilter":
        """Deserialize from bytes."""
        num_bits, num_hashes = struct.unpack_from(">IB", data, 0)
        bf = cls.__new__(cls)
        bf.num_bits = num_bits
        bf.num_hashes = num_hashes
        bf.expected_items = 0
        bf.target_fp_rate = 0.0
        bf._bits = bytearray(data[5:5 + math.ceil(num_bits / 8)])
        bf._count = 0  # unknown after deserialization
        return bf
