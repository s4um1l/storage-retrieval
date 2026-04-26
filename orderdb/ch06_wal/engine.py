"""Write-Ahead Log: sequential durability before in-memory state.

The rule: write to the log BEFORE updating the memtable.
If the process crashes, replay the log to reconstruct the memtable.

WAL record format:
    [length: 4B][crc32: 4B][record_type: 1B][data: length bytes]

Record types:
    PUT(0):        [key: 8B][value: 8B]
    DELETE(1):     [key: 8B]
    CHECKPOINT(2): [] (marks memtable flush — safe to truncate before this)

The CRC protects against torn writes (process crashed mid-write).
On replay, if the CRC doesn't match, we skip that record and all
subsequent records (they're from an incomplete write).
"""

import os
import struct
import zlib
from pathlib import Path
from collections.abc import Iterator
from dataclasses import dataclass
from enum import IntEnum


class RecordType(IntEnum):
    PUT = 0
    DELETE = 1
    CHECKPOINT = 2


@dataclass
class WALRecord:
    record_type: RecordType
    key: int = 0
    value: int = 0
    lsn: int = 0  # log sequence number (byte offset in the WAL)


# Header: length(4B) + crc(4B) + type(1B) = 9 bytes
HEADER_FORMAT = ">IIB"
HEADER_SIZE = struct.calcsize(HEADER_FORMAT)  # 9 bytes

# PUT payload: key(8B) + value(8B) = 16 bytes
PUT_FORMAT = ">QQ"
PUT_SIZE = 16

# DELETE payload: key(8B) = 8 bytes
DELETE_FORMAT = ">Q"
DELETE_SIZE = 8


class WAL:
    """Append-only write-ahead log with CRC-protected records.

    Each write is:
    1. Serialize the record
    2. Compute CRC32 over type + data
    3. Write header + data atomically (single os.write call)
    4. Optionally fsync for durability

    On replay:
    1. Read header
    2. Read data
    3. Verify CRC
    4. If CRC mismatch: stop (torn write from crash)
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._fd: int | None = None
        self._write_offset: int = 0

    def open(self, create: bool = False) -> None:
        flags = os.O_RDWR
        if create:
            flags |= os.O_CREAT | os.O_TRUNC
        self._fd = os.open(str(self.path), flags, 0o644)
        self._write_offset = os.fstat(self._fd).st_size  # type: ignore[arg-type]

    def close(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def __enter__(self) -> "WAL":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def append_put(self, key: int, value: int, sync: bool = False) -> int:
        """Write a PUT record. Returns the LSN (byte offset)."""
        data = struct.pack(PUT_FORMAT, key, value)
        return self._append_record(RecordType.PUT, data, sync)

    def append_delete(self, key: int, sync: bool = False) -> int:
        """Write a DELETE record."""
        data = struct.pack(DELETE_FORMAT, key)
        return self._append_record(RecordType.DELETE, data, sync)

    def append_checkpoint(self, sync: bool = True) -> int:
        """Write a CHECKPOINT record (marks a safe truncation point)."""
        return self._append_record(RecordType.CHECKPOINT, b"", sync)

    def _append_record(self, record_type: RecordType, data: bytes, sync: bool) -> int:
        """Write a single WAL record. Returns LSN."""
        lsn = self._write_offset

        # CRC covers record_type + data
        crc_data = struct.pack("B", record_type) + data
        crc = zlib.crc32(crc_data) & 0xFFFFFFFF

        # Build the full record: header + data
        header = struct.pack(HEADER_FORMAT, len(data), crc, record_type)
        record = header + data

        # Single write for atomicity (up to PIPE_BUF = 4096 on most systems)
        os.pwrite(self._fd, record, self._write_offset)  # type: ignore[arg-type]
        self._write_offset += len(record)

        if sync:
            os.fsync(self._fd)  # type: ignore[arg-type]

        return lsn

    def replay(self, from_offset: int = 0) -> Iterator[WALRecord]:
        """Replay WAL records from a given offset.

        Yields valid records. Stops at the first corrupted record
        (CRC mismatch = torn write from crash).
        """
        offset = from_offset
        file_size = os.fstat(self._fd).st_size  # type: ignore[arg-type]

        while offset + HEADER_SIZE <= file_size:
            # Read header
            header_data = os.pread(self._fd, HEADER_SIZE, offset)  # type: ignore[arg-type]
            if len(header_data) < HEADER_SIZE:
                break

            data_len, stored_crc, record_type = struct.unpack(HEADER_FORMAT, header_data)

            # Read data
            if offset + HEADER_SIZE + data_len > file_size:
                break  # incomplete record

            data = os.pread(self._fd, data_len, offset + HEADER_SIZE)  # type: ignore[arg-type]
            if len(data) < data_len:
                break

            # Verify CRC
            crc_data = struct.pack("B", record_type) + data
            computed_crc = zlib.crc32(crc_data) & 0xFFFFFFFF
            if computed_crc != stored_crc:
                break  # corrupted — stop here

            # Parse record
            record = WALRecord(record_type=RecordType(record_type), lsn=offset)

            if record_type == RecordType.PUT:
                record.key, record.value = struct.unpack(PUT_FORMAT, data)
            elif record_type == RecordType.DELETE:
                record.key = struct.unpack(DELETE_FORMAT, data)[0]
            # CHECKPOINT has no payload

            yield record
            offset += HEADER_SIZE + data_len

    def truncate_before(self, offset: int) -> None:
        """Truncate the WAL up to the given offset.

        In practice, we'd create a new WAL file and delete the old one.
        For simplicity, we just track which offset to replay from.
        """
        # Read remaining data
        remaining = os.pread(  # type: ignore[arg-type]
            self._fd,
            self._write_offset - offset,
            offset,
        )

        # Truncate and rewrite
        os.ftruncate(self._fd, 0)  # type: ignore[arg-type]
        os.pwrite(self._fd, remaining, 0)  # type: ignore[arg-type]
        self._write_offset = len(remaining)

    @property
    def size(self) -> int:
        return self._write_offset

    def sync(self) -> None:
        os.fsync(self._fd)  # type: ignore[arg-type]


class WALStore:
    """LSM Tree with WAL for crash safety.

    Write path: WAL → memtable → (flush) → SSTable
    Crash recovery: replay WAL → rebuild memtable

    This wraps a simple in-memory dict as the memtable (for clarity).
    In production, you'd wire this to the full LSM tree from ch04.
    """

    def __init__(self, directory: str | Path):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self._wal = WAL(self.directory / "wal.log")
        self._memtable: dict[int, int | None] = {}
        self._checkpoint_lsn: int = 0

    def open(self, create: bool = False) -> None:
        self._wal.open(create=create)
        if not create:
            self._recover()

    def close(self) -> None:
        self._wal.close()

    def __enter__(self) -> "WALStore":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def put(self, key: int, value: int, sync: bool = False) -> None:
        """Write to WAL first, then update memtable."""
        self._wal.append_put(key, value, sync=sync)
        self._memtable[key] = value

    def delete(self, key: int, sync: bool = False) -> None:
        """Write delete to WAL, then update memtable."""
        self._wal.append_delete(key, sync=sync)
        self._memtable[key] = None  # tombstone

    def get(self, key: int) -> int | None:
        """Read from memtable (would fall through to SSTables in full impl)."""
        val = self._memtable.get(key)
        if val is None:
            return None
        return val

    def checkpoint(self) -> None:
        """Mark current WAL position as safe. All prior records can be truncated."""
        lsn = self._wal.append_checkpoint(sync=True)
        self._checkpoint_lsn = lsn

    def _recover(self) -> None:
        """Replay WAL to rebuild memtable state."""
        self._memtable.clear()
        for record in self._wal.replay():
            if record.record_type == RecordType.PUT:
                self._memtable[record.key] = record.value
            elif record.record_type == RecordType.DELETE:
                self._memtable[record.key] = None
            elif record.record_type == RecordType.CHECKPOINT:
                self._checkpoint_lsn = record.lsn

    @property
    def memtable_size(self) -> int:
        return len(self._memtable)

    @property
    def wal_size(self) -> int:
        return self._wal.size
