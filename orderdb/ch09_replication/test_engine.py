"""Tests for Chapter 09: Replication — leader-follower and quorum clusters."""

from orderdb.ch09_replication.engine import (
    LeaderFollowerCluster,
    NetworkConfig,
    QuorumCluster,
    ReplicaNode,
)


# ── ReplicaNode ──

class TestReplicaNode:
    def test_put_and_get(self) -> None:
        node = ReplicaNode("n0")
        assert node.put("k", "v1", 1) is True
        result = node.get("k")
        assert result == (1, "v1")

    def test_get_missing_key(self) -> None:
        node = ReplicaNode("n0")
        assert node.get("missing") is None

    def test_version_ordering(self) -> None:
        node = ReplicaNode("n0")
        node.put("k", "v1", 1)
        node.put("k", "v2", 2)
        assert node.get("k") == (2, "v2")

    def test_stale_version_rejected(self) -> None:
        node = ReplicaNode("n0")
        node.put("k", "v2", 2)
        node.put("k", "v1", 1)  # older version, should not overwrite
        assert node.get("k") == (2, "v2")

    def test_kill_and_revive(self) -> None:
        node = ReplicaNode("n0")
        node.put("k", "v1", 1)
        node.kill()
        assert node.put("k", "v2", 2) is False
        assert node.get("k") is None
        node.revive()
        assert node.get("k") == (1, "v1")


# ── Leader-Follower ──

class TestLeaderFollowerWrite:
    def test_write_to_leader(self) -> None:
        cluster = LeaderFollowerCluster(num_followers=2)
        assert cluster.write("order:1", "pizza") is True
        assert cluster.read("order:1") == "pizza"

    def test_write_increments_log(self) -> None:
        cluster = LeaderFollowerCluster(num_followers=1)
        cluster.write("a", 1)
        cluster.write("b", 2)
        assert cluster.log_length == 2


class TestLeaderFollowerRead:
    def test_read_from_leader(self) -> None:
        cluster = LeaderFollowerCluster(num_followers=2)
        cluster.write("menu:pizza", 12)
        assert cluster.read("menu:pizza") == 12

    def test_read_from_follower_before_replication(self) -> None:
        cluster = LeaderFollowerCluster(num_followers=2)
        cluster.write("menu:pizza", 12)
        # Follower hasn't replicated yet — should return None
        assert cluster.read("menu:pizza", from_follower=True, follower_id=0) is None

    def test_read_from_follower_after_replication(self) -> None:
        cluster = LeaderFollowerCluster(num_followers=2)
        cluster.write("menu:pizza", 12)
        cluster.replicate()
        assert cluster.read("menu:pizza", from_follower=True, follower_id=0) == 12
        assert cluster.read("menu:pizza", from_follower=True, follower_id=1) == 12


class TestReplicationLag:
    def test_lag_before_replication(self) -> None:
        cluster = LeaderFollowerCluster(num_followers=2)
        cluster.write("a", 1)
        cluster.write("b", 2)
        cluster.write("c", 3)
        assert cluster.get_lag(0) == 3
        assert cluster.get_lag(1) == 3

    def test_lag_after_partial_replication(self) -> None:
        cluster = LeaderFollowerCluster(num_followers=2)
        for i in range(5):
            cluster.write(f"k{i}", i)
        # Replicate only 2 entries to follower 0
        cluster.replicate(follower_id=0, max_entries=2)
        assert cluster.get_lag(0) == 3
        assert cluster.get_lag(1) == 5  # untouched

    def test_lag_after_full_replication(self) -> None:
        cluster = LeaderFollowerCluster(num_followers=2)
        for i in range(5):
            cluster.write(f"k{i}", i)
        cluster.replicate()
        assert cluster.get_lag(0) == 0
        assert cluster.get_lag(1) == 0

    def test_follower_sees_stale_data(self) -> None:
        """Core replication lag scenario: follower is behind."""
        cluster = LeaderFollowerCluster(num_followers=1)
        cluster.write("price", 10)
        cluster.replicate()

        # Leader updates, follower doesn't replicate yet
        cluster.write("price", 20)
        assert cluster.read("price") == 20  # leader sees latest
        assert cluster.read("price", from_follower=True, follower_id=0) == 10  # stale
        assert cluster.get_lag(0) == 1


# ── Quorum ──

class TestQuorumWriteRead:
    def test_basic_write_read(self) -> None:
        cluster = QuorumCluster(num_nodes=3, write_quorum=2, read_quorum=2)
        assert cluster.write("order:1", "burger") is True
        assert cluster.read("order:1") == "burger"

    def test_write_read_multiple_keys(self) -> None:
        cluster = QuorumCluster(num_nodes=3, write_quorum=2, read_quorum=2)
        cluster.write("a", 1)
        cluster.write("b", 2)
        cluster.write("c", 3)
        assert cluster.read("a") == 1
        assert cluster.read("b") == 2
        assert cluster.read("c") == 3

    def test_latest_version_wins(self) -> None:
        cluster = QuorumCluster(num_nodes=3, write_quorum=2, read_quorum=2)
        cluster.write("k", "old")
        cluster.write("k", "new")
        assert cluster.read("k") == "new"


class TestQuorumMath:
    def test_w_plus_r_greater_than_n(self) -> None:
        cluster = QuorumCluster(num_nodes=3, write_quorum=2, read_quorum=2)
        assert cluster.quorum_ok() is True

    def test_invalid_quorum_raises(self) -> None:
        """W + R <= N should raise ValueError."""
        try:
            QuorumCluster(num_nodes=5, write_quorum=2, read_quorum=2)
            assert False, "Should have raised ValueError"
        except ValueError as e:
            assert "overlap" in str(e).lower()

    def test_majority_quorum(self) -> None:
        """N=5, W=3, R=3 → W+R=6 > 5."""
        cluster = QuorumCluster(num_nodes=5, write_quorum=3, read_quorum=3)
        assert cluster.quorum_ok() is True

    def test_read_one_write_all(self) -> None:
        """N=3, W=3, R=1 → W+R=4 > 3. Strong writes, fast reads."""
        cluster = QuorumCluster(num_nodes=3, write_quorum=3, read_quorum=1)
        assert cluster.quorum_ok() is True
        cluster.write("k", "val")
        assert cluster.read("k") == "val"


class TestNodeFailureHandling:
    def test_quorum_survives_one_node_failure(self) -> None:
        """N=3, W=2, R=2: cluster works with one node down."""
        cluster = QuorumCluster(num_nodes=3, write_quorum=2, read_quorum=2)
        cluster.nodes[2].kill()
        assert cluster.alive_count() == 2
        assert cluster.write("k", "v") is True
        assert cluster.read("k") == "v"

    def test_quorum_fails_with_two_nodes_down(self) -> None:
        """N=3, W=2: if 2 nodes are down, writes fail (only 1 ack)."""
        cluster = QuorumCluster(num_nodes=3, write_quorum=2, read_quorum=2)
        cluster.nodes[1].kill()
        cluster.nodes[2].kill()
        assert cluster.alive_count() == 1
        assert cluster.write("k", "v") is False

    def test_read_fails_below_quorum(self) -> None:
        """If fewer than R nodes respond, read returns None."""
        cluster = QuorumCluster(num_nodes=3, write_quorum=2, read_quorum=2)
        cluster.write("k", "v")
        cluster.nodes[1].kill()
        cluster.nodes[2].kill()
        # Only node-0 responds — below R=2
        assert cluster.read("k") is None

    def test_leader_follower_follower_down(self) -> None:
        """A dead follower doesn't prevent leader writes."""
        cluster = LeaderFollowerCluster(num_followers=2)
        cluster.followers[0].kill()
        assert cluster.write("k", "v") is True
        assert cluster.read("k") == "v"
        # Replication to dead follower fails, live follower succeeds
        cluster.replicate()
        assert cluster.get_lag(0) == 1  # dead follower still behind
        assert cluster.get_lag(1) == 0  # live follower caught up

    def test_node_revive_and_catch_up(self) -> None:
        """After revival, a follower can catch up via replication."""
        cluster = LeaderFollowerCluster(num_followers=1)
        cluster.write("a", 1)
        cluster.write("b", 2)
        cluster.followers[0].kill()
        cluster.replicate()  # fails for dead follower
        assert cluster.get_lag(0) == 2

        cluster.followers[0].revive()
        cluster.replicate()
        assert cluster.get_lag(0) == 0
        assert cluster.read("a", from_follower=True, follower_id=0) == 1
        assert cluster.read("b", from_follower=True, follower_id=0) == 2


class TestNetworkSimulation:
    def test_network_failure_causes_write_failure(self) -> None:
        """100% failure probability → all writes fail."""
        net = NetworkConfig(delay_ms=0, failure_prob=1.0)
        node = ReplicaNode("n0", network=net)
        assert node.put("k", "v", 1) is False

    def test_network_success_with_zero_failure(self) -> None:
        net = NetworkConfig(delay_ms=0, failure_prob=0.0)
        node = ReplicaNode("n0", network=net)
        assert node.put("k", "v", 1) is True
        assert node.get("k") == (1, "v")
