# Chapter 00: Foundations — Files, Pages, Disk I/O, Memory Hierarchy

## The Scene

You've just been hired to build the storage backend for QuickBite, a food delivery startup. Before writing a single line of storage code, you need to understand the hardware. Your CTO says "make it fast" — but fast means different things at different levels of the hardware stack.

A CPU can add two numbers in under a nanosecond. Reading a single page from an SSD takes 100,000 nanoseconds. Reading from a spinning disk takes 10,000,000 nanoseconds. Every storage engine design decision is ultimately about minimizing how many times you cross these latency boundaries.

## Systems Constraints

| Level | Latency | Relative to L1 |
|---|---|---|
| L1 cache | 1 ns | 1x |
| L2 cache | 4 ns | 4x |
| L3 cache | 12 ns | 12x |
| RAM | 100 ns | 100x |
| SSD random read | 100 μs | 100,000x |
| SSD sequential 4KB | 25 μs | 25,000x |
| HDD random read | 10 ms | 10,000,000x |
| HDD sequential 4KB | 200 μs | 200,000x |

Key implications:
- **Minimize disk reads**: Each page read costs ~100μs on SSD
- **Sequential > random**: 2-5x on SSD, 50-100x on HDD
- **Pack data tightly**: More useful data per page = fewer reads
- **Keep hot data in RAM**: 1000x faster than SSD

## Key Concepts

### Pages
The OS and hardware don't read individual bytes. They read in **pages** (typically 4096 bytes). Even if you want 33 bytes (one order), you read a full 4096-byte page. This is why every storage engine in this project is built around page-based I/O.

### Sequential vs Random I/O
Reading pages 0, 1, 2, 3, ... is dramatically faster than reading pages 47, 3, 891, 12, ... because:
- SSDs can pipeline sequential reads and avoid internal seek overhead
- HDDs don't need to physically reposition the read head
- The OS prefetches sequential pages into its page cache

### CPU Cache Lines
CPUs fetch memory in 64-byte cache lines. Contiguous data structures (arrays, packed bytes) let adjacent accesses hit the cache. Pointer-heavy structures (linked lists, hash tables) cause cache misses because each node may be at a different memory address.

## Trade-offs

This chapter introduces no storage engine — it establishes the cost model that every subsequent chapter optimizes against:

| Metric | What it means | Why it matters |
|---|---|---|
| Read amplification | Bytes read / bytes actually needed | More reads = more latency |
| Write amplification | Bytes written / bytes of new data | More writes = more wear, slower |
| Space amplification | Bytes on disk / bytes of actual data | More space = more cost, worse cache |

## Production Depth

Real databases obsess over these fundamentals:
- **PostgreSQL** uses 8KB pages (configurable at compile time)
- **SQLite** defaults to 4KB pages, supports up to 65KB
- **InnoDB** (MySQL) uses 16KB pages
- **RocksDB** uses configurable block sizes (default 4KB) within larger SSTable files

All of them batch operations to minimize random I/O and use buffer pools to keep frequently-accessed pages in RAM.

## Bridge to Chapter 01

Now we understand the cost of reading from disk. The question becomes: how do we organize our order data in a file so we can find what we need efficiently? The simplest answer: just append everything to a file and scan it. That's Chapter 01.

```bash
python -m orderdb.ch01_flat_file
```
