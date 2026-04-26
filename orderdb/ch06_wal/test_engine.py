"""Tests for Chapter 06: WAL and WALStore."""

import os
import struct
import tempfile
import shutil

from orderdb.ch06_wal.engine import (
    WAL, WALRecord, WALStore, RecordType,
    HEADER_FORMAT, HEADER_SIZE,
)


class TestWAL:
    def setup_method(self) -> None:
        self.tmpdir = tempfile.mkdtemp()
        self.path = os.path.join(self.tmpdir, "test.wal")

    def teardown_method(self) -> None:
        shutil.rmtree(self.tmpdir)

    def test_append_and_replay_put(self) -> None:
        wal = WAL(self.path)
        wal.open(create=True)

        wal.append_put(42, 1000)
        wal.append_put(43, 2000)

        records = list(wal.replay())
        assert len(records) == 2
        assert records[0].record_type == RecordType.PUT
        assert records[0].key == 42
        assert records[0].value == 1000
        assert records[1].key == 43

        wal.close()

    def test_append_and_replay_delete(self) -> None:
        wal = WAL(self.path)
        wal.open(create=True)

        wal.append_put(1, 100)
        wal.append_delete(1)

        records = list(wal.replay())
        assert len(records) == 2
        assert records[1].record_type == RecordType.DELETE
        assert records[1].key == 1

        wal.close()

    def test_checkpoint(self) -> None:
        wal = WAL(self.path)
        wal.open(create=True)

        wal.append_put(1, 100)
        wal.append_checkpoint()
        wal.append_put(2, 200)

        records = list(wal.replay())
        assert len(records) == 3
        assert records[1].record_type == RecordType.CHECKPOINT

        wal.close()

    def test_corrupted_record_stops_replay(self) -> None:
        wal = WAL(self.path)
        wal.open(create=True)

        wal.append_put(1, 100)
        wal.append_put(2, 200)
        wal.append_put(3, 300)
        wal.close()

        # Corrupt the second record's CRC
        with open(self.path, "r+b") as f:
            # First record size: HEADER_SIZE + 16 (PUT payload)
            second_record_offset = HEADER_SIZE + 16
            f.seek(second_record_offset + 4)  # skip length, corrupt CRC
            f.write(b"\xff\xff\xff\xff")

        wal2 = WAL(self.path)
        wal2.open()

        records = list(wal2.replay())
        assert len(records) == 1  # only first record is valid
        assert records[0].key == 1

        wal2.close()

    def test_lsn_tracking(self) -> None:
        wal = WAL(self.path)
        wal.open(create=True)

        lsn1 = wal.append_put(1, 100)
        lsn2 = wal.append_put(2, 200)

        assert lsn1 == 0
        assert lsn2 == HEADER_SIZE + 16  # first record size

        records = list(wal.replay())
        assert records[0].lsn == lsn1
        assert records[1].lsn == lsn2

        wal.close()

    def test_persistence(self) -> None:
        wal = WAL(self.path)
        wal.open(create=True)

        wal.append_put(1, 100)
        wal.append_put(2, 200)
        wal.sync()
        wal.close()

        # Reopen and replay
        wal2 = WAL(self.path)
        wal2.open()

        records = list(wal2.replay())
        assert len(records) == 2

        wal2.close()


class TestWALStore:
    def setup_method(self) -> None:
        self.tmpdir = tempfile.mkdtemp()

    def teardown_method(self) -> None:
        shutil.rmtree(self.tmpdir)

    def test_put_and_get(self) -> None:
        store = WALStore(self.tmpdir)
        store.open(create=True)

        store.put(1, 100)
        store.put(2, 200)

        assert store.get(1) == 100
        assert store.get(2) == 200
        assert store.get(3) is None

        store.close()

    def test_delete(self) -> None:
        store = WALStore(self.tmpdir)
        store.open(create=True)

        store.put(1, 100)
        store.delete(1)

        assert store.get(1) is None

        store.close()

    def test_crash_recovery(self) -> None:
        """Simulate crash and recovery via WAL replay."""
        store = WALStore(self.tmpdir)
        store.open(create=True)

        store.put(1, 100)
        store.put(2, 200)
        store.put(3, 300)
        store.delete(2)
        # Don't close cleanly — simulate crash by just closing the WAL
        store._wal.sync()
        store._wal.close()

        # "Crash" — memtable is lost
        # Recovery: open a new store, which replays the WAL
        store2 = WALStore(self.tmpdir)
        store2.open()

        assert store2.get(1) == 100
        assert store2.get(2) is None  # was deleted
        assert store2.get(3) == 300

        store2.close()

    def test_many_operations_recovery(self) -> None:
        store = WALStore(self.tmpdir)
        store.open(create=True)

        for i in range(1000):
            store.put(i, i * 10)
        for i in range(0, 1000, 3):
            store.delete(i)

        store._wal.sync()
        store._wal.close()

        store2 = WALStore(self.tmpdir)
        store2.open()

        for i in range(1000):
            if i % 3 == 0:
                assert store2.get(i) is None, f"Key {i} should be deleted"
            else:
                assert store2.get(i) == i * 10

        store2.close()

    def test_checkpoint(self) -> None:
        store = WALStore(self.tmpdir)
        store.open(create=True)

        store.put(1, 100)
        store.checkpoint()
        store.put(2, 200)

        assert store.get(1) == 100
        assert store.get(2) == 200

        store.close()
