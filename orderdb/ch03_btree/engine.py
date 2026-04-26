"""B-Tree: sorted, balanced, disk-resident index.

A B-tree of order M has these properties:
- Each node holds up to M-1 keys and M children
- All leaves are at the same depth (balanced)
- Each node maps to one disk page (4096 bytes)
- Lookups follow a path from root to leaf: O(log_M N) page reads
- Range queries walk the leaf chain

Node layout on disk (4096 bytes):
    [node_type: 1B]        - 0=internal, 1=leaf
    [num_keys: 2B]         - number of keys in this node
    [next_leaf: 4B]        - leaf nodes: page number of next leaf (0 = none)
    [padding: 1B]          - alignment
    Then for internal nodes:
        [child_0: 4B] [key_0: 8B] [child_1: 4B] [key_1: 8B] ... [child_n: 4B]
        Each entry: key(8B) = order_id, child(4B) = page number
    For leaf nodes:
        [key_0: 8B] [value_0: 8B] [key_1: 8B] [value_1: 8B] ...
        Each entry: key(8B) = order_id, value(8B) = file offset in data file
"""

import os
import struct
from pathlib import Path

from orderdb.ch00_foundations.engine import PAGE_SIZE

# Node header: type(1B) + num_keys(2B) + next_leaf(4B) + pad(1B) = 8 bytes
HEADER_FORMAT = ">BHI B"
HEADER_SIZE = struct.calcsize(HEADER_FORMAT)  # 8 bytes

# Internal node entry: child(4B), with keys(8B) interleaved
# Layout: [child0][key0][child1][key1]...[keyN-1][childN]
# So: N keys need N+1 children = N*12 + 4 bytes
INTERNAL_KEY_SIZE = 8    # uint64 key
INTERNAL_CHILD_SIZE = 4  # uint32 page number

# Leaf node entry: key(8B) + value(8B) = 16 bytes
LEAF_ENTRY_FORMAT = ">QQ"
LEAF_ENTRY_SIZE = struct.calcsize(LEAF_ENTRY_FORMAT)  # 16 bytes

# Capacity calculations
# Internal: HEADER + child0(4) + N*(key(8) + child(4)) <= PAGE_SIZE
# N <= (PAGE_SIZE - HEADER_SIZE - 4) / 12
MAX_INTERNAL_KEYS = (PAGE_SIZE - HEADER_SIZE - INTERNAL_CHILD_SIZE) // (INTERNAL_KEY_SIZE + INTERNAL_CHILD_SIZE)

# Leaf: HEADER + N*(key(8) + value(8)) <= PAGE_SIZE
MAX_LEAF_KEYS = (PAGE_SIZE - HEADER_SIZE) // LEAF_ENTRY_SIZE

NODE_TYPE_INTERNAL = 0
NODE_TYPE_LEAF = 1


class BTreeNode:
    """In-memory representation of a B-tree node."""

    def __init__(self, page_num: int, node_type: int):
        self.page_num = page_num
        self.node_type = node_type
        self.keys: list[int] = []
        self.children: list[int] = []     # page numbers (internal nodes)
        self.values: list[int] = []       # file offsets (leaf nodes)
        self.next_leaf: int = 0           # page number of next leaf

    @property
    def is_leaf(self) -> bool:
        return self.node_type == NODE_TYPE_LEAF

    @property
    def is_full(self) -> bool:
        if self.is_leaf:
            return len(self.keys) >= MAX_LEAF_KEYS
        return len(self.keys) >= MAX_INTERNAL_KEYS

    def serialize(self) -> bytes:
        """Serialize this node to exactly PAGE_SIZE bytes."""
        buf = bytearray(PAGE_SIZE)
        struct.pack_into(HEADER_FORMAT, buf, 0,
                         self.node_type, len(self.keys), self.next_leaf, 0)

        offset = HEADER_SIZE
        if self.is_leaf:
            for i in range(len(self.keys)):
                struct.pack_into(">QQ", buf, offset, self.keys[i], self.values[i])
                offset += LEAF_ENTRY_SIZE
        else:
            # Write: child0, key0, child1, key1, ..., keyN-1, childN
            for i in range(len(self.keys)):
                struct.pack_into(">I", buf, offset, self.children[i])
                offset += 4
                struct.pack_into(">Q", buf, offset, self.keys[i])
                offset += 8
            # Last child
            if self.children:
                struct.pack_into(">I", buf, offset, self.children[len(self.keys)])

        return bytes(buf)

    @classmethod
    def deserialize(cls, page_num: int, data: bytes) -> "BTreeNode":
        """Deserialize PAGE_SIZE bytes into a BTreeNode."""
        node_type, num_keys, next_leaf, _ = struct.unpack_from(HEADER_FORMAT, data, 0)
        node = cls(page_num, node_type)
        node.next_leaf = next_leaf

        offset = HEADER_SIZE
        if node.is_leaf:
            for _ in range(num_keys):
                key, value = struct.unpack_from(">QQ", data, offset)
                node.keys.append(key)
                node.values.append(value)
                offset += LEAF_ENTRY_SIZE
        else:
            for i in range(num_keys):
                child = struct.unpack_from(">I", data, offset)[0]
                offset += 4
                key = struct.unpack_from(">Q", data, offset)[0]
                offset += 8
                node.children.append(child)
                node.keys.append(key)
            # Last child
            if num_keys > 0:
                child = struct.unpack_from(">I", data, offset)[0]
                node.children.append(child)

        return node


class BTree:
    """Disk-resident B-tree index.

    The tree is stored in a file where each page (4096 bytes) is one node.
    Page 0 is a metadata page (stores root page number and next free page).
    Pages 1+ are tree nodes.
    """

    # Metadata page layout: root_page(4B) + next_free_page(4B)
    META_FORMAT = ">II"

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._fd: int | None = None
        self._root_page: int = 0
        self._next_free: int = 0
        self._page_reads: int = 0
        self._page_writes: int = 0

    def open(self, create: bool = False) -> None:
        flags = os.O_RDWR
        if create:
            flags |= os.O_CREAT | os.O_TRUNC
        self._fd = os.open(str(self.path), flags, 0o644)

        if create:
            # Write metadata page, then create root leaf node
            self._next_free = 2  # page 0 = meta, page 1 = root leaf
            self._root_page = 1

            root = BTreeNode(1, NODE_TYPE_LEAF)
            self._write_meta()
            self._write_node(root)
        else:
            self._read_meta()

        self._page_reads = 0
        self._page_writes = 0

    def close(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def __enter__(self) -> "BTree":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    @property
    def stats(self) -> dict[str, int]:
        return {
            "page_reads": self._page_reads,
            "page_writes": self._page_writes,
        }

    def reset_stats(self) -> None:
        self._page_reads = 0
        self._page_writes = 0

    def _alloc_page(self) -> int:
        """Allocate a new page number."""
        page = self._next_free
        self._next_free += 1
        self._write_meta()
        return page

    def _write_meta(self) -> None:
        data = bytearray(PAGE_SIZE)
        struct.pack_into(self.META_FORMAT, data, 0, self._root_page, self._next_free)
        os.pwrite(self._fd, bytes(data), 0)  # type: ignore[arg-type]

    def _read_meta(self) -> None:
        data = os.pread(self._fd, PAGE_SIZE, 0)  # type: ignore[arg-type]
        self._root_page, self._next_free = struct.unpack_from(self.META_FORMAT, data, 0)

    def _read_node(self, page_num: int) -> BTreeNode:
        data = os.pread(self._fd, PAGE_SIZE, page_num * PAGE_SIZE)  # type: ignore[arg-type]
        self._page_reads += 1
        return BTreeNode.deserialize(page_num, data)

    def _write_node(self, node: BTreeNode) -> None:
        os.pwrite(self._fd, node.serialize(), node.page_num * PAGE_SIZE)  # type: ignore[arg-type]
        self._page_writes += 1

    def search(self, key: int) -> int | None:
        """Search for a key. Returns the value (file offset) or None.

        Follows a path from root to leaf. At each level, binary search
        for the correct child pointer. O(log_M N) page reads.
        """
        node = self._read_node(self._root_page)

        while not node.is_leaf:
            # Find the child to follow
            idx = self._find_child_index(node, key)
            node = self._read_node(node.children[idx])

        # Search within the leaf
        for i, k in enumerate(node.keys):
            if k == key:
                return node.values[i]
        return None

    def range_scan(self, lo: int, hi: int) -> list[tuple[int, int]]:
        """Return all (key, value) pairs where lo <= key <= hi.

        Find the leaf containing lo, then walk the leaf chain until
        we pass hi. This is why leaves are linked — range queries
        don't need to go back up the tree.
        """
        # Find the starting leaf
        node = self._read_node(self._root_page)
        while not node.is_leaf:
            idx = self._find_child_index(node, lo)
            node = self._read_node(node.children[idx])

        # Walk the leaf chain
        results = []
        while True:
            for i, k in enumerate(node.keys):
                if lo <= k <= hi:
                    results.append((k, node.values[i]))
                elif k > hi:
                    return results

            if node.next_leaf == 0:
                break
            node = self._read_node(node.next_leaf)

        return results

    def insert(self, key: int, value: int) -> None:
        """Insert a key-value pair into the B-tree.

        If the root is full, split it first (this is how the tree grows taller).
        Then insert into the appropriate leaf, splitting as needed on the way down.
        """
        root = self._read_node(self._root_page)

        if root.is_full:
            # Split the root: create a new root with the old root as its only child
            new_root_page = self._alloc_page()
            new_root = BTreeNode(new_root_page, NODE_TYPE_INTERNAL)
            new_root.children.append(root.page_num)

            self._split_child(new_root, 0)
            self._write_node(new_root)

            self._root_page = new_root_page
            self._write_meta()
            root = new_root

        self._insert_nonfull(root, key, value)

    def _find_child_index(self, node: BTreeNode, key: int) -> int:
        """Binary search for the child index to follow for a given key."""
        lo, hi = 0, len(node.keys)
        while lo < hi:
            mid = (lo + hi) // 2
            if node.keys[mid] <= key:
                lo = mid + 1
            else:
                hi = mid
        return lo

    def _insert_nonfull(self, node: BTreeNode, key: int, value: int) -> None:
        """Insert into a node that is guaranteed not full."""
        if node.is_leaf:
            # Find insertion position (keep sorted)
            pos = 0
            while pos < len(node.keys) and node.keys[pos] < key:
                pos += 1

            # Update if key exists
            if pos < len(node.keys) and node.keys[pos] == key:
                node.values[pos] = value
                self._write_node(node)
                return

            node.keys.insert(pos, key)
            node.values.insert(pos, value)
            self._write_node(node)
        else:
            # Find the child to descend into
            idx = self._find_child_index(node, key)
            child = self._read_node(node.children[idx])

            if child.is_full:
                self._split_child(node, idx)
                # After split, determine which of the two children to use
                if key > node.keys[idx]:
                    idx += 1
                child = self._read_node(node.children[idx])

            self._insert_nonfull(child, key, value)

    def _split_child(self, parent: BTreeNode, child_idx: int) -> None:
        """Split a full child node into two half-full nodes.

        This is the core B-tree operation. The median key moves up to
        the parent, and the child splits into left (keys < median)
        and right (keys > median).
        """
        child = self._read_node(parent.children[child_idx])
        new_page = self._alloc_page()
        new_node = BTreeNode(new_page, child.node_type)

        if child.is_leaf:
            mid = len(child.keys) // 2

            # Right half goes to new node
            new_node.keys = child.keys[mid:]
            new_node.values = child.values[mid:]

            # Left half stays in child
            child.keys = child.keys[:mid]
            child.values = child.values[:mid]

            # Maintain leaf chain
            new_node.next_leaf = child.next_leaf
            child.next_leaf = new_page

            # Promote first key of new node to parent
            promote_key = new_node.keys[0]
        else:
            mid = len(child.keys) // 2

            # The median key moves up, it doesn't stay in either child
            promote_key = child.keys[mid]

            new_node.keys = child.keys[mid + 1:]
            new_node.children = child.children[mid + 1:]

            child.keys = child.keys[:mid]
            child.children = child.children[:mid + 1]

        # Insert the promoted key and new child into parent
        parent.keys.insert(child_idx, promote_key)
        parent.children.insert(child_idx + 1, new_page)

        self._write_node(child)
        self._write_node(new_node)
        self._write_node(parent)

    def height(self) -> int:
        """Return the height of the tree (1 = just root leaf)."""
        h = 1
        node = self._read_node(self._root_page)
        while not node.is_leaf:
            node = self._read_node(node.children[0])
            h += 1
        return h

    def count(self) -> int:
        """Count all keys by walking leaves."""
        total = 0
        node = self._read_node(self._root_page)
        while not node.is_leaf:
            node = self._read_node(node.children[0])
        while True:
            total += len(node.keys)
            if node.next_leaf == 0:
                break
            node = self._read_node(node.next_leaf)
        return total

    def sync(self) -> None:
        os.fsync(self._fd)  # type: ignore[arg-type]
