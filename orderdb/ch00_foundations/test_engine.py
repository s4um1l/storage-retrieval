"""Tests for Chapter 00: PagedFile and I/O foundations."""

import os
import tempfile

from orderdb.ch00_foundations.engine import PagedFile, PAGE_SIZE


class TestPagedFile:
    def setup_method(self) -> None:
        self.tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
        self.tmp.close()
        self.path = self.tmp.name

    def teardown_method(self) -> None:
        os.unlink(self.path)

    def test_write_and_read_page(self) -> None:
        pf = PagedFile(self.path)
        pf.open(create=True)

        data = b"hello" + b"\x00" * (PAGE_SIZE - 5)
        pf.write_page(0, data)

        result = pf.read_page(0)
        assert result == data
        pf.close()

    def test_multiple_pages(self) -> None:
        pf = PagedFile(self.path)
        pf.open(create=True)

        for i in range(10):
            data = bytes([i % 256]) * PAGE_SIZE
            pf.write_page(i, data)

        for i in range(10):
            result = pf.read_page(i)
            assert result == bytes([i % 256]) * PAGE_SIZE

        pf.close()

    def test_num_pages(self) -> None:
        pf = PagedFile(self.path)
        pf.open(create=True)

        assert pf.num_pages == 0

        pf.write_page(0, b"\x00" * PAGE_SIZE)
        assert pf.num_pages == 1

        pf.write_page(1, b"\x00" * PAGE_SIZE)
        assert pf.num_pages == 2

        pf.close()

    def test_append_page(self) -> None:
        pf = PagedFile(self.path)
        pf.open(create=True)

        page0 = pf.append_page(b"\x01" * PAGE_SIZE)
        page1 = pf.append_page(b"\x02" * PAGE_SIZE)

        assert page0 == 0
        assert page1 == 1
        assert pf.read_page(0) == b"\x01" * PAGE_SIZE
        assert pf.read_page(1) == b"\x02" * PAGE_SIZE

        pf.close()

    def test_overwrite_page(self) -> None:
        pf = PagedFile(self.path)
        pf.open(create=True)

        pf.write_page(0, b"\x01" * PAGE_SIZE)
        pf.write_page(0, b"\x02" * PAGE_SIZE)

        assert pf.read_page(0) == b"\x02" * PAGE_SIZE
        pf.close()

    def test_context_manager(self) -> None:
        pf = PagedFile(self.path)
        pf.open(create=True)

        with pf:
            pf.write_page(0, b"\xAB" * PAGE_SIZE)

        # File should be closed, reopen to verify data persisted
        pf2 = PagedFile(self.path)
        pf2.open()
        assert pf2.read_page(0) == b"\xAB" * PAGE_SIZE
        pf2.close()

    def test_page_size_assertion(self) -> None:
        pf = PagedFile(self.path)
        pf.open(create=True)

        try:
            pf.write_page(0, b"too short")
            assert False, "Should have raised AssertionError"
        except AssertionError:
            pass

        pf.close()
