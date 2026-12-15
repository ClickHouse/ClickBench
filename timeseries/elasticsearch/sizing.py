"""Host-derived Elasticsearch shard and query-heap sizing."""

from __future__ import annotations


def shard_count(
    total_samples: int,
    docs_per_shard: int,
    shards_per_cpu: int,
    max_shards: int,
    vcpus: int,
) -> int:
    """Return primary shard count for a single-node TSDS backfill.

    Uses Elastic's 200-million-document guidance until the host CPU cap
    or the hard max binds. XXL would otherwise allocate about 2140
    primaries on one node.
    """
    if docs_per_shard < 1 or shards_per_cpu < 1 or max_shards < 1 or vcpus < 1:
        raise ValueError("shard sizing inputs must be >= 1")
    from_docs = (int(total_samples) + int(docs_per_shard) - 1) // int(docs_per_shard)
    cap = int(shards_per_cpu) * int(vcpus)
    return max(1, min(from_docs, cap, int(max_shards)))


def query_heap_g(mem_kb: int) -> int | None:
    """Return query-phase heap size in GiB, or None when RAM is unknown.

    Hosts at or below 64 GiB use 75 percent of RAM, capped at 30g, so
    compressed ordinary object pointers stay available. Larger hosts use
    50 percent of RAM so PromQL aggregations can use the extra memory.
    """
    mem_kb = int(mem_kb)
    if mem_kb <= 0:
        return None
    mem_gib = mem_kb // 1048576
    if mem_gib > 64:
        heap_g = mem_kb // 2 // 1048576
    else:
        heap_g = mem_kb * 3 // 4 // 1048576
        heap_g = min(heap_g, 30)
    return max(heap_g, 1)


def main(argv: list[str] | None = None) -> int:
    import sys

    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print(
            "usage: python3 elasticsearch/sizing.py shards "
            "TOTAL DOCS_PER_SHARD SHARDS_PER_CPU MAX_SHARDS VCPUS\n"
            "       python3 elasticsearch/sizing.py heap MEM_KB",
            file=sys.stderr,
        )
        return 2
    cmd = args[0]
    try:
        if cmd == "shards" and len(args) == 6:
            print(
                shard_count(
                    int(args[1]),
                    int(args[2]),
                    int(args[3]),
                    int(args[4]),
                    int(args[5]),
                )
            )
            return 0
        if cmd == "heap" and len(args) == 2:
            heap = query_heap_g(int(args[1]))
            print("auto" if heap is None else f"{heap}g")
            return 0
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    print("usage: python3 elasticsearch/sizing.py shards|heap ...", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
