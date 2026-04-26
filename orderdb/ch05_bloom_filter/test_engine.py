"""Tests for Chapter 05: Bloom Filter."""

from orderdb.ch05_bloom_filter.engine import BloomFilter


class TestBloomFilter:
    def test_no_false_negatives(self) -> None:
        """Items added must always be found."""
        bf = BloomFilter(1000, 0.01)
        for i in range(1000):
            bf.add(i)

        for i in range(1000):
            assert bf.might_contain(i), f"False negative for key {i}"

    def test_false_positive_rate(self) -> None:
        """False positive rate should be close to target."""
        n = 10_000
        bf = BloomFilter(n, 0.01)
        for i in range(n):
            bf.add(i)

        # Test with keys NOT in the set
        false_positives = 0
        test_n = 10_000
        for i in range(n, n + test_n):
            if bf.might_contain(i):
                false_positives += 1

        fp_rate = false_positives / test_n
        assert fp_rate < 0.05, f"FP rate too high: {fp_rate:.3f}"

    def test_empty_filter(self) -> None:
        bf = BloomFilter(100, 0.01)
        assert not bf.might_contain(42)

    def test_count(self) -> None:
        bf = BloomFilter(100)
        bf.add(1)
        bf.add(2)
        bf.add(3)
        assert bf.count == 3

    def test_memory_efficiency(self) -> None:
        """At 1% FP rate, should use ~10 bits per key."""
        bf = BloomFilter(10_000, 0.01)
        for i in range(10_000):
            bf.add(i)

        bits_per_key = bf.bits_per_key
        assert 8 < bits_per_key < 12, f"Expected ~10 bits/key, got {bits_per_key:.1f}"

    def test_serialize_roundtrip(self) -> None:
        bf = BloomFilter(100, 0.01)
        for i in range(100):
            bf.add(i)

        data = bf.serialize()
        bf2 = BloomFilter.deserialize(data)

        for i in range(100):
            assert bf2.might_contain(i), f"Lost key {i} after deserialize"

    def test_theoretical_fp_rate(self) -> None:
        bf = BloomFilter(1000, 0.01)
        for i in range(1000):
            bf.add(i)

        theoretical = bf.theoretical_fp_rate()
        assert 0.005 < theoretical < 0.02

    def test_different_fp_rates(self) -> None:
        """Higher target FP rate should use fewer bits."""
        bf_strict = BloomFilter(1000, 0.001)
        bf_loose = BloomFilter(1000, 0.1)

        assert bf_strict.num_bits > bf_loose.num_bits
        assert bf_strict.num_hashes > bf_loose.num_hashes
