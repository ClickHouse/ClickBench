import heapq
import sys

import mojo_duckdb as md
import numpy as np
import pyarrow.parquet as pq


def column(name):
    table = pq.read_table("hits.parquet", columns=[name])
    return table.column(0).to_numpy()


def nonzero(name):
    values = column(name)
    return md.filter(values, md.not_equal(values, 0))


def frequencies(keys):
    groups = md.group_by(keys, np.ones(keys.size))
    return zip(groups.keys, groups.count)


def run(operation):
    match operation.split():
        case ["check"]:
            if md.count(np.ones(1)) != 1:
                sys.exit("Mojo kernel check failed")
        case ["count", name]:
            print(md.count(column(name)))
        case ["count_nonzero", name]:
            print(md.count(nonzero(name)))
        case ["sum_count_avg", first, second]:
            totals = md.aggregate(column(first))
            print(int(totals.sum), totals.count, md.avg(column(second)))
        case ["count_distinct", name]:
            keys = column(name)
            groups = md.group_by(keys, np.ones(keys.size))
            print(len(groups.keys))
        case ["min_max", name]:
            values = md.aggregate(column(name))
            print(int(values.min), int(values.max))
        case ["nonzero_frequencies", name]:
            keys = nonzero(name).astype(np.int64)
            for key, count in sorted(frequencies(keys), key=lambda row: -row[1]):
                print(key, count)
        case ["top_counts", name, limit]:
            groups = frequencies(column(name))
            for key, count in heapq.nlargest(int(limit), groups, key=lambda row: row[1]):
                print(key, count)
        case ["shifted_sums", name, count]:
            values = column(name)
            sums = (int(md.sum(md.add(values, i))) for i in range(1, int(count)))
            print(int(md.sum(values)), *sums)
        case _:
            sys.exit(f"Unsupported operation: {operation}")


if __name__ == "__main__":
    run(sys.argv[1])
