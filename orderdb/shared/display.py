"""Terminal output helpers for demos and benchmarks."""


def header(chapter: str, title: str) -> None:
    """Print a chapter header."""
    print()
    print("=" * 64)
    print(f"  {chapter}: {title}")
    print("=" * 64)
    print()


def section(title: str) -> None:
    """Print a section divider."""
    print()
    print(f"--- {title} ---")
    print()


def table(headers: list[str], rows: list[list[str]], col_width: int = 18) -> None:
    """Print a simple text table."""
    fmt = " | ".join(f"{{:<{col_width}}}" for _ in headers)
    print(fmt.format(*headers))
    print("-+-".join("-" * col_width for _ in headers))
    for row in rows:
        print(fmt.format(*row))


def kv(label: str, value: str) -> None:
    """Print a key-value pair."""
    print(f"  {label:<30s} {value}")
