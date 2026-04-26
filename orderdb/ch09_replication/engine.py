"""Replication engine: leader-follower and quorum-based clusters.

Leader-Follower:
    One leader accepts all writes and appends them to a replication log.
    Followers consume the log asynchronously, so they may lag behind.

    write(key, value) → leader appends to log → followers catch up
    read(key, from_follower=False) → leader (strong) or follower (stale)

Quorum:
    N nodes, W = write quorum, R = read quorum.
    W + R > N guarantees at least one node in a read quorum has the latest write.

    write(key, value) → send to all N, wait for W acks
    read(key) → query R nodes, return the version with the highest timestamp

Simulated network:
    Configurable per-node delay and failure probability to model real clusters.
"""

from __future__ import annotations

import random
import time
from dataclasses import dataclass, field
from typing import Any


# ── Simulated Network ──

@dataclass
class NetworkConfig:
    """Configurable delay and failure for simulated network calls."""
    delay_ms: float = 0.0        # average delay in ms (0 = instant)
    failure_prob: float = 0.0    # probability that a call fails [0, 1)

    def simulate(self) -> bool:
        """Simulate a network call. Returns True if the call succeeds."""
        if self.delay_ms > 0:
            jitter = random.uniform(0.5, 1.5) * self.delay_ms / 1000
            time.sleep(jitter)
        if self.failure_prob > 0 and random.random() < self.failure_prob:
            return False
        return True


# ── Replica Node ──

class ReplicaNode:
    """Simple key-value store simulating a single database node.

    Each key has a versioned value: (version, value). The version is a
    monotonically increasing integer used to determine recency during
    quorum reads.
    """

    def __init__(self, node_id: str, network: NetworkConfig | None = None) -> None:
        self.node_id = node_id
        self.network = network or NetworkConfig()
        self._data: dict[str, tuple[int, Any]] = {}   # key → (version, value)
        self._alive: bool = True

    def put(self, key: str, value: Any, version: int) -> bool:
        """Write a key-value pair at the given version.

        Returns False if the node is down or the network call fails.
        """
        if not self._alive:
            return False
        if not self.network.simulate():
            return False
        # Only accept if version is >= current version for the key
        cur = self._data.get(key)
        if cur is None or version >= cur[0]:
            self._data[key] = (version, value)
        return True

    def get(self, key: str) -> tuple[int, Any] | None:
        """Read the current (version, value) for a key.

        Returns None if the node is down, the network fails, or the key
        doesn't exist.
        """
        if not self._alive:
            return None
        if not self.network.simulate():
            return None
        return self._data.get(key)

    def kill(self) -> None:
        """Simulate node failure."""
        self._alive = False

    def revive(self) -> None:
        """Bring node back online."""
        self._alive = True

    @property
    def alive(self) -> bool:
        return self._alive


# ── Replication Log Entry ──

@dataclass
class LogEntry:
    """A single entry in the replication log."""
    seq: int          # sequence number (1-based)
    key: str
    value: Any
    version: int      # wall-clock version / logical timestamp


# ── Leader-Follower Cluster ──

class LeaderFollowerCluster:
    """Asynchronous leader-follower replication.

    The leader holds the authoritative data and appends every write to a
    replication log. Followers consume the log but may fall behind
    (replication lag).

    Parameters
    ----------
    num_followers : int
        Number of follower nodes.
    network : NetworkConfig | None
        Optional network simulation config applied to all nodes.
    """

    def __init__(
        self,
        num_followers: int = 2,
        network: NetworkConfig | None = None,
    ) -> None:
        self.leader = ReplicaNode("leader", network)
        self.followers: list[ReplicaNode] = [
            ReplicaNode(f"follower-{i}", network) for i in range(num_followers)
        ]
        self._log: list[LogEntry] = []
        self._follower_offsets: list[int] = [0] * num_followers  # consumed up to
        self._version: int = 0

    # ── Writes ──

    def write(self, key: str, value: Any) -> bool:
        """Write to the leader and append to the replication log.

        Returns True if the leader accepted the write.
        """
        self._version += 1
        ok = self.leader.put(key, value, self._version)
        if not ok:
            self._version -= 1
            return False
        entry = LogEntry(
            seq=len(self._log) + 1,
            key=key,
            value=value,
            version=self._version,
        )
        self._log.append(entry)
        return True

    # ── Reads ──

    def read(self, key: str, from_follower: bool = False, follower_id: int = 0) -> Any | None:
        """Read a key from the leader (default) or a specific follower.

        When reading from a follower the result may be stale if the
        follower hasn't caught up with the replication log.
        """
        if from_follower:
            if follower_id < 0 or follower_id >= len(self.followers):
                raise ValueError(f"Invalid follower_id: {follower_id}")
            result = self.followers[follower_id].get(key)
            return result[1] if result else None
        result = self.leader.get(key)
        return result[1] if result else None

    # ── Replication ──

    def replicate(self, follower_id: int | None = None, max_entries: int | None = None) -> int:
        """Pull pending log entries into one or all followers.

        Parameters
        ----------
        follower_id : int | None
            If given, replicate only to that follower. Otherwise replicate
            to all followers.
        max_entries : int | None
            Maximum number of log entries to apply per follower (simulates
            bandwidth / speed limits). None = apply all pending.

        Returns the total number of entries applied across all targeted
        followers.
        """
        targets = (
            [follower_id] if follower_id is not None
            else range(len(self.followers))
        )
        total_applied = 0
        for fid in targets:
            offset = self._follower_offsets[fid]
            pending = self._log[offset:]
            if max_entries is not None:
                pending = pending[:max_entries]
            for entry in pending:
                ok = self.followers[fid].put(entry.key, entry.value, entry.version)
                if ok:
                    self._follower_offsets[fid] += 1
                    total_applied += 1
                else:
                    break  # stop on failure (node down or network)
        return total_applied

    # ── Lag ──

    def get_lag(self, follower_id: int) -> int:
        """Return how many log entries the follower is behind the leader."""
        if follower_id < 0 or follower_id >= len(self.followers):
            raise ValueError(f"Invalid follower_id: {follower_id}")
        return len(self._log) - self._follower_offsets[follower_id]

    # ── Introspection ──

    @property
    def log_length(self) -> int:
        return len(self._log)

    @property
    def num_followers(self) -> int:
        return len(self.followers)


# ── Quorum Cluster ──

class QuorumCluster:
    """Quorum-based replication (Dynamo-style).

    Parameters
    ----------
    num_nodes : int (N)
        Total number of replica nodes.
    write_quorum : int (W)
        Minimum acks required for a write to succeed.
    read_quorum : int (R)
        Minimum responses required for a read to succeed.

    Guarantee: W + R > N ensures overlap — at least one node in the read
    set will have the latest write.
    """

    def __init__(
        self,
        num_nodes: int = 3,
        write_quorum: int = 2,
        read_quorum: int = 2,
        network: NetworkConfig | None = None,
    ) -> None:
        if write_quorum + read_quorum <= num_nodes:
            raise ValueError(
                f"W({write_quorum}) + R({read_quorum}) must be > N({num_nodes}) "
                f"for overlap guarantee"
            )
        self.num_nodes = num_nodes
        self.write_quorum = write_quorum
        self.read_quorum = read_quorum
        self.nodes: list[ReplicaNode] = [
            ReplicaNode(f"node-{i}", network) for i in range(num_nodes)
        ]
        self._version: int = 0

    def write(self, key: str, value: Any) -> bool:
        """Write to all nodes, succeed if at least W ack.

        Returns True if the quorum was met.
        """
        self._version += 1
        acks = 0
        for node in self.nodes:
            if node.put(key, value, self._version):
                acks += 1
        if acks >= self.write_quorum:
            return True
        # Quorum not met — the write is considered failed.
        # In a real system we'd roll back; here we just report failure.
        self._version -= 1
        return False

    def read(self, key: str) -> Any | None:
        """Query all nodes, collect R responses, return the value with
        the highest version number.

        Returns None if fewer than R nodes respond or none have the key.
        """
        responses: list[tuple[int, Any]] = []
        for node in self.nodes:
            result = node.get(key)
            if result is not None:
                responses.append(result)
        if len(responses) < self.read_quorum:
            return None
        # Return the value with the highest version
        responses.sort(key=lambda r: r[0], reverse=True)
        return responses[0][1]

    def quorum_ok(self) -> bool:
        """Check whether W + R > N holds."""
        return self.write_quorum + self.read_quorum > self.num_nodes

    def alive_count(self) -> int:
        """Number of nodes that are currently alive."""
        return sum(1 for n in self.nodes if n.alive)
