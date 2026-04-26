"""MVCC Store: snapshot isolation via version chains.

Each key maps to a chain of versions, newest first:

    key → [(txn_id=5, value="v3", deleted=False),
            (txn_id=3, value="v2", deleted=False),
            (txn_id=1, value="v1", deleted=False)]

Read rule:
    A transaction with id T sees the latest version where version.txn_id <= T.

Write rule:
    A put/delete at txn_id T prepends a new version to the chain.

GC rule:
    Given the oldest active transaction id, prune versions that are no longer
    visible to any active reader. Keep only the latest version visible to
    that oldest txn, plus all newer versions.

This gives us snapshot isolation: readers never block writers, writers never
block readers. Each transaction sees a consistent point-in-time view.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Version:
    """A single version of a key's value."""
    txn_id: int
    value: Any
    is_deleted: bool = False

    def __repr__(self) -> str:
        if self.is_deleted:
            return f"Version(txn={self.txn_id}, DELETED)"
        return f"Version(txn={self.txn_id}, value={self.value!r})"


class MVCCStore:
    """In-memory key-value store with MVCC snapshot isolation.

    Version chains are stored as lists sorted newest-first. Every write
    (put or delete) prepends a new version. Reads walk the chain to find
    the latest version visible to the reading transaction.
    """

    def __init__(self) -> None:
        # key → list of Version, newest first
        self._versions: dict[str, list[Version]] = {}
        self._next_txn: int = 1

    # ── Transaction management ──

    def begin_txn(self) -> int:
        """Start a new transaction. Returns a monotonically increasing txn id."""
        txn_id = self._next_txn
        self._next_txn += 1
        return txn_id

    # ── Writes ──

    def put(self, txn_id: int, key: str, value: Any) -> None:
        """Write a new version of key visible from txn_id onward."""
        version = Version(txn_id=txn_id, value=value, is_deleted=False)
        if key not in self._versions:
            self._versions[key] = []
        # Insert at the front (newest first).
        # Find the correct position to maintain newest-first ordering.
        chain = self._versions[key]
        idx = 0
        while idx < len(chain) and chain[idx].txn_id > txn_id:
            idx += 1
        chain.insert(idx, version)

    def delete(self, txn_id: int, key: str) -> None:
        """Mark key as deleted at txn_id (tombstone version)."""
        version = Version(txn_id=txn_id, value=None, is_deleted=True)
        if key not in self._versions:
            self._versions[key] = []
        chain = self._versions[key]
        idx = 0
        while idx < len(chain) and chain[idx].txn_id > txn_id:
            idx += 1
        chain.insert(idx, version)

    # ── Reads ──

    def get(self, txn_id: int, key: str) -> Any | None:
        """Read the latest version of key visible to txn_id.

        Walks the version chain (newest first) and returns the first
        version where version.txn_id <= txn_id. If that version is a
        tombstone, returns None.
        """
        chain = self._versions.get(key)
        if chain is None:
            return None

        for v in chain:
            if v.txn_id <= txn_id:
                if v.is_deleted:
                    return None
                return v.value
        return None

    def scan(self, txn_id: int, lo: str, hi: str) -> list[tuple[str, Any]]:
        """Range scan: return all (key, value) pairs where lo <= key < hi,
        using versions visible to txn_id.

        Keys with tombstone-visible versions are excluded.
        """
        results = []
        for key in sorted(self._versions.keys()):
            if key < lo:
                continue
            if key >= hi:
                break
            value = self.get(txn_id, key)
            if value is not None:
                results.append((key, value))
        return results

    # ── Garbage collection ──

    def gc(self, oldest_active_txn: int) -> int:
        """Prune versions no longer visible to any active transaction.

        For each key, keep:
        - All versions with txn_id >= oldest_active_txn (still needed)
        - The latest version with txn_id < oldest_active_txn (needed as
          the "base" version for oldest_active_txn to see)

        Returns the number of versions pruned.
        """
        pruned = 0
        keys_to_delete = []

        for key, chain in self._versions.items():
            if not chain:
                keys_to_delete.append(key)
                continue

            # Partition: versions >= threshold, and versions < threshold
            new_chain: list[Version] = []
            found_base = False

            for v in chain:
                if v.txn_id >= oldest_active_txn:
                    new_chain.append(v)
                elif not found_base:
                    # Keep the first (newest) version below the threshold
                    new_chain.append(v)
                    found_base = True
                else:
                    pruned += 1

            if not new_chain:
                keys_to_delete.append(key)
            else:
                self._versions[key] = new_chain

        for key in keys_to_delete:
            del self._versions[key]

        return pruned

    # ── Introspection ──

    def version_count(self, key: str) -> int:
        """Return the number of versions for a key."""
        return len(self._versions.get(key, []))

    def total_versions(self) -> int:
        """Return the total number of versions across all keys."""
        return sum(len(chain) for chain in self._versions.values())

    def keys(self) -> list[str]:
        """Return all keys that have at least one version."""
        return sorted(self._versions.keys())

    def get_chain(self, key: str) -> list[Version]:
        """Return the version chain for a key (for debugging/display)."""
        return list(self._versions.get(key, []))
