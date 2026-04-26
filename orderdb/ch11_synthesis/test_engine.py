"""Tests for Chapter 11: OrderDB Synthesis Engine."""

import tempfile
import shutil

from orderdb.ch11_synthesis.engine import (
    OrderDB,
    PROFILES,
    DECISION_MATRIX,
    recommend,
)


class TestOrderDB:
    def setup_method(self) -> None:
        self.tmpdir = tempfile.mkdtemp()

    def teardown_method(self) -> None:
        shutil.rmtree(self.tmpdir)

    def test_put_and_get(self) -> None:
        db = OrderDB(self.tmpdir)
        db.open(create=True)

        db.execute("put", key=1, value=100)
        db.execute("put", key=2, value=200)
        db.execute("put", key=3, value=300)

        assert db.execute("get", key=1) == 100
        assert db.execute("get", key=2) == 200
        assert db.execute("get", key=3) == 300
        assert db.execute("get", key=999) is None

        db.close()

    def test_delete(self) -> None:
        db = OrderDB(self.tmpdir)
        db.open(create=True)

        db.execute("put", key=1, value=100)
        assert db.execute("get", key=1) == 100

        db.execute("delete", key=1)
        assert db.execute("get", key=1) is None

        db.close()

    def test_scan(self) -> None:
        db = OrderDB(self.tmpdir)
        db.open(create=True)

        for i in range(10):
            db.execute("put", key=i, value=i * 10)

        result = db.execute("scan", lo=3, hi=7)
        assert result == [(3, 30), (4, 40), (5, 50), (6, 60), (7, 70)]

        db.close()

    def test_overwrite(self) -> None:
        db = OrderDB(self.tmpdir)
        db.open(create=True)

        db.execute("put", key=1, value=100)
        db.execute("put", key=1, value=999)

        assert db.execute("get", key=1) == 999

        db.close()

    def test_stats_tracking(self) -> None:
        db = OrderDB(self.tmpdir)
        db.open(create=True)

        db.execute("put", key=1, value=100)
        db.execute("get", key=1)
        db.execute("scan", lo=0, hi=10)

        stats = db.execute("stats")
        assert stats["puts"] == 1
        assert stats["gets"] == 1
        assert stats["scans"] == 1

        db.close()

    def test_flush_on_full_memtable(self) -> None:
        """When memtable is full, data should be flushed and still readable."""
        db = OrderDB(self.tmpdir, profile="read_heavy")  # small memtable (1024)
        db.open(create=True)

        # Write more than memtable_size entries to trigger flush
        n = 2000
        for i in range(n):
            db.execute("put", key=i, value=i * 10)

        assert db.stats["flushes"] > 0

        # All data should still be readable
        for i in range(n):
            assert db.execute("get", key=i) == i * 10, f"Key {i} not found"

        db.close()

    def test_context_manager(self) -> None:
        with OrderDB(self.tmpdir) as db:
            db.open(create=True)
            db.execute("put", key=1, value=100)
            assert db.execute("get", key=1) == 100


class TestConfigurationProfiles:
    def setup_method(self) -> None:
        self.tmpdir = tempfile.mkdtemp()

    def teardown_method(self) -> None:
        shutil.rmtree(self.tmpdir)

    def test_profiles_exist(self) -> None:
        assert "write_heavy" in PROFILES
        assert "read_heavy" in PROFILES
        assert "balanced" in PROFILES

    def test_write_heavy_has_large_memtable(self) -> None:
        assert PROFILES["write_heavy"]["memtable_size"] > PROFILES["read_heavy"]["memtable_size"]

    def test_read_heavy_has_tight_bloom(self) -> None:
        assert PROFILES["read_heavy"]["bloom_filter_fp_rate"] < PROFILES["balanced"]["bloom_filter_fp_rate"]

    def test_read_heavy_compacts_aggressively(self) -> None:
        assert PROFILES["read_heavy"]["compaction_threshold"] < PROFILES["write_heavy"]["compaction_threshold"]

    def test_configure_changes_profile(self) -> None:
        db = OrderDB(self.tmpdir, profile="balanced")
        db.open(create=True)

        assert db.profile == "balanced"
        assert db.config["memtable_size"] == 4096

        db.configure("write_heavy")
        assert db.profile == "write_heavy"
        assert db.config["memtable_size"] == 8192

        db.close()

    def test_configure_invalid_profile(self) -> None:
        db = OrderDB(self.tmpdir)
        db.open(create=True)

        try:
            db.configure("nonexistent")
            assert False, "Should have raised ValueError"
        except ValueError:
            pass

        db.close()

    def test_each_profile_description(self) -> None:
        for name, config in PROFILES.items():
            assert "description" in config, f"Profile {name} missing description"
            assert len(config["description"]) > 20, f"Profile {name} description too short"


class TestDecisionFramework:
    def test_decision_matrix_has_entries(self) -> None:
        assert len(DECISION_MATRIX) >= 8

    def test_each_entry_has_required_keys(self) -> None:
        for key, entry in DECISION_MATRIX.items():
            assert "approach" in entry, f"Missing approach for {key}"
            assert "chapters" in entry, f"Missing chapters for {key}"
            assert "example" in entry, f"Missing example for {key}"
            assert "reason" in entry, f"Missing reason for {key}"

    def test_recommend_read_heavy_range(self) -> None:
        result = recommend(10.0, True, "large", "strong")
        assert "B-tree" in result
        assert "ch03_btree" in result

    def test_recommend_write_heavy_range(self) -> None:
        result = recommend(0.1, True, "large", "strong")
        assert "LSM" in result
        assert "ch04_lsm_tree" in result

    def test_recommend_write_heavy_no_range(self) -> None:
        result = recommend(0.1, False, "large", "eventual")
        assert "Append" in result or "log" in result or "hash" in result

    def test_recommend_read_heavy_point_lookups(self) -> None:
        result = recommend(10.0, False, "small", "eventual")
        assert "Hash" in result or "hash" in result

    def test_recommend_returns_string(self) -> None:
        result = recommend(1.0, True, "large", "strong")
        assert isinstance(result, str)
        assert len(result) > 10

    def test_recommend_fallback(self) -> None:
        """Even unusual combinations should return a recommendation."""
        result = recommend(5.0, True, "tiny", "relaxed")
        assert isinstance(result, str)
        assert len(result) > 10
