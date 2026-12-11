The translation is sent to the server as one Rayfall expression, evaluated as
`(timeit (set rf-result <translation>))`, and the result is printed with `show`.
The query must evaluate to a single table with the output columns in order.
Use `(do ...)` with `let` bindings for intermediate tables, not `set`: CTEs,
derived tables and subqueries become bindings, joins become the join functions
of the documentation. A correlated subquery can often be rewritten as a join with
an aggregated table. Give null only when no rewrite keeps the result.

All queries run in one server: a `set` binding stays for the queries that follow.
A binding must not take the name of a built-in function, which it hides
(`dd` is the day of the month). The built-in names:
abs acos all alter and anti-join anti-mask any apply as asc asin asof-join
assert-fact at atan avg avgs bin binr bot ceil cols concat cos count cov cross
cut date datoms dd de del delete deltas desc dev dev_pop dict differ distinct
div diverse dl-add-edb dl-eval dl-free dl-program dl-provenance dl-query
dl-stratify do dow doy drop enlist env eval except exit exp fill fills filter
find first fkeys flip floor fn fold fold-left fold-right fold-while format
full-join get gram group guid hh iasc identical idesc if in inner-join insert
inv key lag last lead left-join let like list load log lower lsq map map-left
map-right mavg max maxs mcount mdev med meta min mins minute mm mmax mmin mmu
mode modify msum mvar neg nil? norm not not-in or parse pearson_corr percentile
pivot pmap pow prds print println prior prod pull quantile query quote raise
rand rank ratios raze rc read read-bytes read-limits read-value reciprocal
remove replace repr resolve retract-fact return reverse rotate round row rule
scan scan-eav scan-left scan-right scov sect select semi-mask ser set show
signum sin split sqrt ss stddev str-find str-join strlen substr sum sums
sym-name table take tan til time timeit times top trim trunc try type ungroup
unify union union-all update upper upsert value var var_pop wavg where while
window window-join window-join1 within write write-bytes wsum xasc xbar xcol
xcols xdesc xgroup xkey xrank yyyy
