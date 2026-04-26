"""LSM Tree: Log-Structured Merge Tree with SSTables.

Write path: insert into in-memory memtable (sorted). When memtable
is full, flush to disk as an immutable SSTable (sorted string table).

Read path: check memtable first, then SSTables from newest to oldest.
First match wins (newest version of the key).

Compaction: merge multiple SSTables into one using merge-sort.
Reduces the number of SSTables to check on reads.

This gives us:
- Write performance of flat files (sequential I/O only)
- Read performance approaching B-trees (sorted, can binary search)
- Sorted access for range queries

The cost: reads may check multiple SSTables (read amplification).
That's what Bloom filters (ch05) will help with.
"""

import bisect
import os
import struct
from pathlib import Path
from collections.abc import Iterator

# SSTable format:
# [data block 0][data block 1]...[index block][index_offset: 4B][num_entries: 4B][magic: 4B]
#
# Data block: sequence of (key: 8B, value: 8B) pairs, sorted by key
# Index block: sequence of (first_key: 8B, block_offset: 4B) pairs
# Magic: 0x53535401 ("SST\x01")

ENTRY_FORMAT = ">QQ"  # key(8B) + value(8B) = 16 bytes
ENTRY_SIZE = 16
BLOCK_SIZE = 4096
ENTRIES_PER_BLOCK = BLOCK_SIZE // ENTRY_SIZE  # 256
INDEX_ENTRY_FORMAT = ">QI"  # first_key(8B) + block_offset(4B) = 12 bytes
INDEX_ENTRY_SIZE = 12
FOOTER_FORMAT = ">III"  # index_offset(4B) + num_entries(4B) + magic(4B)
FOOTER_SIZE = 12
SST_MAGIC = 0x53535401

# Tombstone marker: value with all bits set means "deleted"
TOMBSTONE = 0xFFFFFFFFFFFFFFFF


class Memtable:
    """In-memory sorted key-value store.

    Uses a sorted list with bisect for O(log N) insert and O(log N) lookup.
    A skip list or red-black tree would be more efficient in C, but in Python
    bisect.insort on a list is actually fast due to CPython's optimized C code.
    """

    def __init__(self, max_size: int = 4096):
        self._entries: list[tuple[int, int]] = []  # sorted by key
        self.max_size = max_size
        self._size = 0

    @property
    def is_full(self) -> bool:
        return self._size >= self.max_size

    @property
    def size(self) -> int:
        return self._size

    def put(self, key: int, value: int) -> None:
        idx = bisect.bisect_left(self._entries, (key,))
        if idx < len(self._entries) and self._entries[idx][0] == key:
            self._entries[idx] = (key, value)
        else:
            self._entries.insert(idx, (key, value))
            self._size += 1

    def get(self, key: int) -> int | None:
        idx = bisect.bisect_left(self._entries, (key,))
        if idx < len(self._entries) and self._entries[idx][0] == key:
            return self._entries[idx][1]
        return None

    def delete(self, key: int) -> None:
        """Mark a key as deleted with a tombstone."""
        self.put(key, TOMBSTONE)

    def range_scan(self, lo: int, hi: int) -> list[tuple[int, int]]:
        start = bisect.bisect_left(self._entries, (lo,))
        result = []
        for i in range(start, len(self._entries)):
            k, v = self._entries[i]
            if k > hi:
                break
            if v != TOMBSTONE:
                result.append((k, v))
        return result

    def entries(self) -> list[tuple[int, int]]:
        """Return all entries in sorted order (for flushing to SSTable)."""
        return list(self._entries)

    def clear(self) -> None:
        self._entries.clear()
        self._size = 0


class SSTable:
    """Immutable sorted file of key-value pairs with block index.

    On-disk format:
        [data blocks...] - each block is 4096 bytes of sorted (key, value) pairs
        [index block]    - maps first key of each block to block offset
        [footer]         - index offset + entry count + magic number

    Reads use the index to binary search for the right block,
    then scan within the block. 2 reads per lookup: index + data block.
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._index: list[tuple[int, int]] = []  # (first_key, block_offset)
        self._num_entries: int = 0

    @staticmethod
    def write(path: str | Path, entries: list[tuple[int, int]]) -> "SSTable":
        """Write sorted entries to a new SSTable file."""
        path = Path(path)
        index: list[tuple[int, int]] = []

        with open(path, "wb") as f:
            block_buf = bytearray()
            block_offset = 0

            for i, (key, value) in enumerate(entries):
                if len(block_buf) == 0:
                    index.append((key, block_offset))

                block_buf += struct.pack(ENTRY_FORMAT, key, value)

                if len(block_buf) >= BLOCK_SIZE:
                    f.write(block_buf)
                    block_offset += len(block_buf)
                    block_buf = bytearray()

            # Write remaining partial block
            if block_buf:
                f.write(block_buf)
                block_offset += len(block_buf)

            # Write index block
            index_offset = block_offset
            for first_key, boff in index:
                f.write(struct.pack(INDEX_ENTRY_FORMAT, first_key, boff))

            # Write footer
            f.write(struct.pack(FOOTER_FORMAT, index_offset, len(entries), SST_MAGIC))

        sst = SSTable(path)
        sst._index = index
        sst._num_entries = len(entries)
        return sst

    def open(self) -> None:
        """Load the index from the SSTable footer."""
        file_size = os.path.getsize(self.path)
        with open(self.path, "rb") as f:
            # Read footer
            f.seek(file_size - FOOTER_SIZE)
            index_offset, self._num_entries, magic = struct.unpack(
                FOOTER_FORMAT, f.read(FOOTER_SIZE)
            )
            assert magic == SST_MAGIC, f"Invalid SSTable magic: {magic:#x}"

            # Read index
            f.seek(index_offset)
            index_size = file_size - FOOTER_SIZE - index_offset
            index_data = f.read(index_size)

            self._index = []
            for i in range(0, len(index_data), INDEX_ENTRY_SIZE):
                if i + INDEX_ENTRY_SIZE <= len(index_data):
                    first_key, boff = struct.unpack_from(INDEX_ENTRY_FORMAT, index_data, i)
                    self._index.append((first_key, boff))

    def get(self, key: int) -> int | None:
        """Look up a key. Returns value or None.

        Uses the block index to find the right block, then scans it.
        """
        # Binary search the index to find the right block
        block_idx = bisect.bisect_right([k for k, _ in self._index], key) - 1
        if block_idx < 0:
            return None

        _, block_offset = self._index[block_idx]

        # Determine block end
        if block_idx + 1 < len(self._index):
            block_end = self._index[block_idx + 1][1]
        else:
            # Last block: read up to index offset
            with open(self.path, "rb") as f:
                f.seek(os.path.getsize(self.path) - FOOTER_SIZE)
                index_offset = struct.unpack(FOOTER_FORMAT, f.read(FOOTER_SIZE))[0]
            block_end = index_offset

        # Read and scan the block
        with open(self.path, "rb") as f:
            f.seek(block_offset)
            block_data = f.read(block_end - block_offset)

        for i in range(0, len(block_data), ENTRY_SIZE):
            if i + ENTRY_SIZE > len(block_data):
                break
            k, v = struct.unpack_from(ENTRY_FORMAT, block_data, i)
            if k == key:
                return v
            if k > key:
                break

        return None

    def range_scan(self, lo: int, hi: int) -> list[tuple[int, int]]:
        """Scan all entries where lo <= key <= hi."""
        results = []

        # Find starting block
        block_idx = bisect.bisect_right([k for k, _ in self._index], lo) - 1
        if block_idx < 0:
            block_idx = 0

        with open(self.path, "rb") as f:
            f.seek(os.path.getsize(self.path) - FOOTER_SIZE)
            index_offset = struct.unpack(FOOTER_FORMAT, f.read(FOOTER_SIZE))[0]

            while block_idx < len(self._index):
                _, block_offset = self._index[block_idx]

                if block_idx + 1 < len(self._index):
                    block_end = self._index[block_idx + 1][1]
                else:
                    block_end = index_offset

                f.seek(block_offset)
                block_data = f.read(block_end - block_offset)

                found_in_range = False
                for i in range(0, len(block_data), ENTRY_SIZE):
                    if i + ENTRY_SIZE > len(block_data):
                        break
                    k, v = struct.unpack_from(ENTRY_FORMAT, block_data, i)
                    if k > hi:
                        return results
                    if lo <= k <= hi and v != TOMBSTONE:
                        results.append((k, v))
                        found_in_range = True
                    elif k >= lo:
                        found_in_range = True

                block_idx += 1

        return results

    def scan_all(self) -> Iterator[tuple[int, int]]:
        """Iterate all entries in sorted order."""
        with open(self.path, "rb") as f:
            f.seek(os.path.getsize(self.path) - FOOTER_SIZE)
            index_offset = struct.unpack(FOOTER_FORMAT, f.read(FOOTER_SIZE))[0]

            f.seek(0)
            data = f.read(index_offset)

        for i in range(0, len(data), ENTRY_SIZE):
            if i + ENTRY_SIZE > len(data):
                break
            k, v = struct.unpack_from(ENTRY_FORMAT, data, i)
            yield k, v

    @property
    def num_entries(self) -> int:
        return self._num_entries

    @property
    def first_key(self) -> int | None:
        return self._index[0][0] if self._index else None

    @property
    def last_key(self) -> int | None:
        # Would need to read last entry; approximate with last index key
        return self._index[-1][0] if self._index else None


def merge_sstables(inputs: list[SSTable], output_path: str | Path) -> SSTable:
    """Merge multiple SSTables into one using k-way merge sort.

    For duplicate keys, the entry from the FIRST input wins (newest).
    Tombstones are preserved during compaction (needed until all levels merged).
    """
    iterators = [sst.scan_all() for sst in inputs]
    heads: list[tuple[int, int, int] | None] = []  # (key, value, source_idx)

    # Initialize heads
    for i, it in enumerate(iterators):
        entry = next(it, None)
        if entry is not None:
            heads.append((entry[0], entry[1], i))
        else:
            heads.append(None)

    merged: list[tuple[int, int]] = []
    last_key = None

    while any(h is not None for h in heads):
        # Find minimum key among all heads
        min_key = None
        min_idx = -1
        for i, h in enumerate(heads):
            if h is not None:
                if min_key is None or h[0] < min_key or (h[0] == min_key and i < min_idx):
                    min_key = h[0]
                    min_idx = i

        if min_idx == -1:
            break

        key, value, src = heads[min_idx]

        # Advance the chosen iterator
        entry = next(iterators[src], None)
        if entry is not None:
            heads[src] = (entry[0], entry[1], src)
        else:
            heads[src] = None

        # Skip duplicate keys (keep first = newest)
        if key == last_key:
            # Also skip all other heads with the same key
            for i, h in enumerate(heads):
                if h is not None and h[0] == key:
                    entry = next(iterators[i], None)
                    heads[i] = (entry[0], entry[1], i) if entry else None
            continue

        merged.append((key, value))
        last_key = key

        # Skip other iterators with same key
        for i, h in enumerate(heads):
            if h is not None and h[0] == key:
                entry = next(iterators[i], None)
                heads[i] = (entry[0], entry[1], i) if entry else None

    return SSTable.write(output_path, merged)


class LSMTree:
    """Log-Structured Merge Tree.

    Combines a Memtable (fast writes) with SSTables (sorted disk files).

    Write path: put → memtable → flush when full → new SSTable
    Read path: memtable → SSTable_newest → SSTable_next → ... (first match wins)
    Compaction: merge SSTables to reduce read amplification
    """

    def __init__(self, directory: str | Path, memtable_size: int = 4096):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self._memtable = Memtable(max_size=memtable_size)
        self._sstables: list[SSTable] = []  # newest first
        self._next_sst_id: int = 0
        self._flush_count: int = 0
        self._compact_count: int = 0

    def open(self) -> None:
        """Scan directory for existing SSTables and load their indexes."""
        sst_files = sorted(self.directory.glob("sst_*.dat"), reverse=True)
        for f in sst_files:
            sst = SSTable(f)
            sst.open()
            self._sstables.append(sst)
            # Extract ID from filename
            sst_id = int(f.stem.split("_")[1])
            self._next_sst_id = max(self._next_sst_id, sst_id + 1)

    def put(self, key: int, value: int) -> None:
        """Write a key-value pair."""
        if self._memtable.is_full:
            self._flush()
        self._memtable.put(key, value)

    def delete(self, key: int) -> None:
        """Delete a key by writing a tombstone."""
        if self._memtable.is_full:
            self._flush()
        self._memtable.delete(key)

    def get(self, key: int) -> int | None:
        """Read a key. Checks memtable first, then SSTables newest-to-oldest.

        Returns None if not found. Returns TOMBSTONE if deleted.
        """
        # Check memtable
        val = self._memtable.get(key)
        if val is not None:
            return None if val == TOMBSTONE else val

        # Check SSTables (newest first)
        for sst in self._sstables:
            val = sst.get(key)
            if val is not None:
                return None if val == TOMBSTONE else val

        return None

    def range_scan(self, lo: int, hi: int) -> list[tuple[int, int]]:
        """Range query across memtable and all SSTables.

        Merges results, preferring newer entries for duplicate keys.
        """
        # Collect from all sources (memtable first = newest)
        sources = [self._memtable.range_scan(lo, hi)]
        for sst in self._sstables:
            sources.append(sst.range_scan(lo, hi))

        # Merge: for duplicate keys, keep first (newest) entry
        seen = set()
        results = []
        for source in sources:
            for k, v in source:
                if k not in seen:
                    seen.add(k)
                    if v != TOMBSTONE:
                        results.append((k, v))

        results.sort(key=lambda x: x[0])
        return results

    def _flush(self) -> None:
        """Flush memtable to a new SSTable."""
        if self._memtable.size == 0:
            return

        sst_path = self.directory / f"sst_{self._next_sst_id:06d}.dat"
        self._next_sst_id += 1

        entries = self._memtable.entries()
        sst = SSTable.write(sst_path, entries)
        sst._index = []  # reload cleanly
        sst.open()

        self._sstables.insert(0, sst)  # newest first
        self._memtable.clear()
        self._flush_count += 1

    def compact(self) -> None:
        """Merge all SSTables into one.

        Simple strategy: merge everything. Real LSM trees use leveled
        or tiered compaction, but the merge-sort step is the same.
        """
        if len(self._sstables) < 2:
            return

        output_path = self.directory / f"sst_{self._next_sst_id:06d}.dat"
        self._next_sst_id += 1

        merged = merge_sstables(self._sstables, output_path)
        merged.open()

        # Remove old SSTables
        for sst in self._sstables:
            sst.path.unlink()

        self._sstables = [merged]
        self._compact_count += 1

    @property
    def stats(self) -> dict[str, int]:
        return {
            "memtable_size": self._memtable.size,
            "num_sstables": len(self._sstables),
            "flush_count": self._flush_count,
            "compact_count": self._compact_count,
        }

    def flush(self) -> None:
        """Public flush — for when you want to force memtable to disk."""
        self._flush()
