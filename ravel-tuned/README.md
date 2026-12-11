# Ravel (with column sums)

This is the [`ravel`](../ravel/README.md) entry with one difference: the load
and the server keep Ravel's default and write, into every commit record, each
typed integer column's sum and its count of zero values. The `ravel` entry
passes `--no-declared-stat-aggregates` to `ravel-cli load` and to
`ravel-server`, which withholds them.

With those figures present, four statements are answered from the commit
records without reading a data object:

- q2, `COUNT(*) WHERE "AdvEngineID" <> 0`
- q3, `SUM("AdvEngineID"), COUNT(*), AVG("ResolutionWidth")`
- q4, `AVG("UserID")`
- q30, the 90 sums over `ResolutionWidth`

That is pre-aggregation under this benchmark's rules, so the entry is marked
`"tuned": "yes"` and is out of competition. Every other file is the same as in
`ravel`: the same release (`./install` pins it), queries, mapping, load
geometry and object store. See the `ravel` README for how the entry works.

The figures are written for every typed integer column, not chosen for these
statements. They add 151,429 bytes to the data size on a machine that writes
222 objects.

In the v0.37.0 results (`results/20261128`) the four statements take 0.014 to
0.080 s hot and 0.047 to 0.152 s cold across the seven machines. After each
run the same store was asked the four statements once more: no data object was
opened, and every segment was answered from the commit record, 620 of 620 on
c6a.large, 443 of 443 on c6a.xlarge, 422 of 422 on c6a.2xlarge and 222 of 222
on the other four. Those results were measured with these scripts when they
were the `ravel` entry's, before the two entries were split.
