The translation is sent to the server as one Rayfall expression, evaluated as
`(timeit (set rf-result <translation>))`, and the result is printed with `show`.
The query must evaluate to a single table with the output columns in order.
Use `(do ...)` with `let` bindings for intermediate tables, not `set`: CTEs,
derived tables and subqueries become bindings, joins become the join functions
of the documentation. A correlated subquery can often be rewritten as a join with
an aggregated table. Give null only when no rewrite keeps the result.

All queries run in one server: a `set` binding stays for the queries that follow.
A binding must not take the name of a built-in function, which it hides
(`dd` is the day of the month). The built-in functions, one per line: the call
with its arguments, then what it does.
(+ <left: num, date, time, timestamp or timespan> <right: the same kinds>) - Addition
(- <left: num, date, time, timestamp or timespan> <right: the same kinds>) - Subtraction
(* <left: num or timespan> <right: num or timespan>) - Multiplication
(/ <left: num or timespan> <right: num>) - Float division (always returns f64)
(% <left: num> <right: num>) - Modulo (remainder)
(div <left: num> <right: num>) - Floor division, promoted type
(pow <base: num> <exponent: num>) - Power (x^y, returns f64; lowers in query expressions)
(> <left: any> <right: a comparable value of the same kind>) - Greater than
(< <left: any> <right: a comparable value of the same kind>) - Less than
(>= <left: any> <right: a comparable value of the same kind>) - Greater than or equal
(<= <left: any> <right: a comparable value of the same kind>) - Less than or equal
(== <left: any> <right: a value of the same kind>) - Equal
(!= <left: any> <right: a value of the same kind>) - Not equal
(not <x: bool or num, atom or vector>) - Logical NOT; element-wise over a BOOL, numeric or temporal vector (zero and null are not true)
(neg <x: num, atom or vector>) - Negate value
(floor <x: num, atom or vector>) - Floor (round down)
(ceil <x: num, atom or vector>) - Ceiling (round up)
(abs <x: num, atom or vector>) - Absolute value
(sqrt <x: num, atom or vector>) - Square root (returns f64)
(log <x: num, atom or vector>) - Natural logarithm
(exp <x: num, atom or vector>) - Exponential (e^x)
(sin <x: num, atom or vector>) - Sine, radians; returns f64
(asin <x: num, atom or vector>) - Arcsine, radians; out-of-domain values return `0Nf`
(cos <x: num, atom or vector>) - Cosine, radians; returns f64
(acos <x: num, atom or vector>) - Arccosine, radians; out-of-domain values return `0Nf`
(tan <x: num, atom or vector>) - Tangent, radians; returns f64
(atan <x: num, atom or vector>) - Arctangent, radians; returns f64
(reciprocal <x: num, atom or vector>) - Reciprocal `1/x`; zero returns `0Nf`
(signum <x: num, atom or vector>) - Sign as i64: `-1`, `0`, or `1`; null stays null
(round <x: num, atom or vector>) - Round to nearest integer
(sum <x: num, atom, vector or list>) - Sum of all elements
(prod <x: num, atom, vector or list>) - Product of all non-null numeric elements; empty/all-null returns `1`
(avg <x: num, atom, vector or list>) - Arithmetic mean
(med <x: num, atom, vector or list>) - Median value (returns f64); a vector of another type than numbers and temporals is a type error, empty or not
(min <x: vector, atom or list>) or (min <a: num> <b: num>) - Reduce one vector, or choose the element-wise minimum of two values, in their promoted type (null lowest); f32 input answers f32
(max <x: vector, atom or list>) or (max <a: num> <b: num>) - Reduce one vector, or choose the element-wise maximum of two values, in their promoted type (null lowest); f32 input answers f32
(var <x: num, atom, vector or list>) - Sample variance; a vector of another type than numbers and temporals is a type error, empty or not
(var_pop <x: num, atom, vector or list>) - Population variance
(dev <x: num, atom, vector or list>) - Population standard deviation; a vector of another type than numbers and temporals is a type error, empty or not
(stddev <x: num, atom, vector or list>) - Sample standard deviation (Bessel-corrected; not an alias of `dev`); a vector of another type than numbers and temporals is a type error, empty or not
(mode <x: atom, vector or list>) - Most frequent non-null value; ties keep the first encountered value
(all <x: numeric or bool vector>) - True if every non-null numeric element is truthy; empty/all-null returns `true`
(any <x: numeric or bool vector>) - True if any non-null numeric element is truthy; empty/all-null returns `false`
(count <x: any collection>) - Count of elements
(first <x: vector or list>) - First element of a vector
(last <x: vector or list>) - Last element of a vector
(cov <x: numeric vector> <y: numeric vector>) - Population covariance over paired non-null numeric inputs
(scov <x: numeric vector> <y: numeric vector>) - Sample covariance over paired non-null numeric inputs
(pearson_corr <x: numeric vector> <y: numeric vector>) - Pearson correlation over paired non-null numeric inputs
(wavg <weights: numeric vector> <values: numeric vector>) - Weighted average, `wsum / sum(weights)`; null for zero total weight
(wsum <weights: numeric vector> <values: numeric vector>) - Weighted sum, `sum(weights * values)`, skipping null pairs
(percentile <x: numeric vector> <p: num in 0..100>) - Exact linear-interpolated percentile; probability is `0..100`
(quantile <x: numeric vector> <p: num in 0..1>) - Exact linear-interpolated quantile; probability is `0.0..1.0`; a vector of another type than numbers and temporals is a type error, empty or not
(mmu <a: numeric vector or list of rows> <b: numeric vector or list of rows>) - Matrix product: matrix × matrix, matrix × vector, vector × matrix; two vectors give their dot product (an F64 atom)
(lsq <b: numeric vector or list of rows> <a: square matrix as a list of rows>) - `(lsq b a)` is `b mmu inv a` for a square `a`; for an `a` with more columns than rows, the least-squares solution
(mavg <window: int> <x: numeric vector>) - Moving average over trailing N rows and non-null values
(mcount <window: int> <x: numeric vector>) - Moving non-null count over trailing N rows
(mdev <window: int> <x: numeric vector>) - Moving population standard deviation over trailing N rows and non-null values
(mmax <window: int> <x: numeric vector>) - Moving maximum over trailing N rows; f32 input stays f32
(mmin <window: int> <x: numeric vector>) - Moving minimum over trailing N rows; f32 input stays f32
(msum <window: int> <x: numeric vector>) - Moving sum over trailing N rows; nulls are skipped
(mvar <window: int> <x: numeric vector>) - Moving population variance over trailing N rows and non-null values
(xrank <buckets: int> <x: numeric vector>) - Assign N rank buckets (quantile ranking)
(lag <x: vector> [<n: int>]) - Shift values one row back, or `n` rows; the first rows are null/sentinel
(lead <x: vector> [<n: int>]) - Shift values one row forward, or `n` rows; the last rows are null/sentinel
(deltas <x: numeric vector>) - Adjacent differences, of the type `-` gives: TIMESTAMP → TIMESPAN, TIME → TIMESPAN, DATE → I32 (days), TIMESPAN → TIMESPAN, other integers → I64, floats → F64; first row is null
(ratios <x: numeric vector>) - Adjacent ratios as f64; first row is null
(fills <x: vector>) - Forward-fill nullable vectors, or every column of a table
(sums <x: numeric vector>) - Running sum; nulls are skipped
(avgs <x: numeric vector>) - Running average over non-null values
(mins <x: vector>) - Running minimum; f32 input stays f32
(maxs <x: vector>) - Running maximum; f32 input stays f32
(prds <x: numeric vector>) - Running product; nulls are skipped
(differ <x: vector>) - Boolean change flag versus previous row; first row is true
(asc <x: vector>) - Sort ascending
(desc <x: vector>) - Sort descending
(iasc <x: vector>) - Indices that would sort ascending (grade up)
(idesc <x: vector>) - Indices that would sort descending (grade down)
(rank <x: vector>) - Rank of each element (0-based)
(distinct <x: vector or list>) - Remove duplicates, keeping each value at its first occurrence
(diverse <x: vector or list>) - Check if all elements are unique (no duplicates)
(group <x: vector or list>) - Group indices by value (returns dict)
(reverse <x: vector or list>) - Reverse element order; a table reverses its rows (columns and types kept), a dictionary its entries (keys and values together)
(raze <x: list of vectors>) - Flatten a list of vectors into one vector
(where <mask: B8 vector>) - Indices where boolean vector is true
(til <n: i64 atom>) - Generate range [0..n)
(guid <n: int>) - Generate a vector of N v4 GUIDs, seeded from the OS (`(guid 0)` → `[]`)
(bin <sorted: I64 vector> <value: i64 atom or I64 vector>) - Binary search — left boundary (sorted input)
(binr <sorted: I64 vector> <value: i64 atom or I64 vector>) - Binary search — right boundary (sorted input)
(top <x: vector> <n: int>) - Largest N elements (descending); a `LIST` of atoms of one numeric or temporal type as its vector
(bot <x: vector> <n: int>) - Smallest N elements (ascending); a `LIST` of atoms of one numeric or temporal type as its vector
(take <collection: vector, list, str, dict or table> <count: int, or a [start amount] range>) - Take first N elements (negative N takes from end); past the length it cycles
(drop <collection: vector, list, str, dict or table> <count: int>) - Drop first N elements (negative N drops from end)
(rotate <collection: vector, list, str, dict or table> <count: int>) - Rotate left by N positions (negative rotates right)
(filter <x: vector, list, str or table> <mask: B8 vector, one boolean per element of x>) - Keep elements where boolean mask is true
(cut <x: vector or list> <indices: sorted integer vector>) - Split a collection at sorted 0-based indices
(within <x: vector or atom> <range: a [lo hi] vector>) - Check which elements fall within an inclusive `[lo hi]` range: `(and (>= x lo) (<= x hi))`, for every pair of types the comparisons accept, nulls ranked as they rank them
(find <x: vector or list> <value>) - Find index of first occurrence; a date, time or timestamp finds one of another of those types by its instant, as `==` meets them
(in <value: atom or vector> <set: vector or list>) - Membership test; a string in a list is one whole value; a date, time or timestamp meets one of another of those types by its instant, as `==` does
(not-in <value: atom or vector> <set: vector or list>) - Negated membership test
(except <a: vector or list> <b: vector or list>) - Elements of A not in B. Not a set: the duplicates of A are kept
(sect <a: vector or list> <b: vector or list>) - Elements of A that are also in B. Not a set: the duplicates of A are kept
(union <a: vector or list> <b: vector or list>) - Set union: distinct elements of the left operand, then those of the right it lacks, in order of first appearance
(cross <a: vector or list> <b: vector or list>) - Cartesian product as pairs
(concat <left: atom, vector, list, dict or table> <right: any two atoms, vectors or lists, but an atom and a vector only of the atom's type (a str and a STR vector join cell by cell); a dict with a dict; a table with a table that has each of its columns, of the same types>) - Join two atoms, vectors or lists, mixed types giving a list
(fill <replacement: atom> <x: vector>) - Replace null values; the replacement is the first argument; f32 input stays f32
(xbar <x: numeric or temporal vector> <bucket: non-zero num>) - Round down to nearest multiple (bucketing); with a float operand it is `floor(x / b) * b` in a query as in a direct call, `(xbar 0.5 0.1)` → `0.5` ([#2744](https://github.com/RayforceDB/rayforce/issues/2744))
(rand <count: i64 or i32 atom> <max: i64 or i32 atom, above 0>) - N random integers, uniform from 0 up to, not including, `max` (any positive I64); **deterministic**: the same sequence in every process, on every platform
(at <collection: vector, list, str, dict or table> <index: int, an integer vector, or a dict key>) - Index a collection; vector keys batch dictionary lookups. A typed vector indexed by an integer vector keeps its type: a null or out-of-range index gives the type's null (`false`/`0x00` for BOOL/U8)
(get <source: dict or table> <key: sym>) - Lookup key in dict or column in table
(identical <a: any> <b: any>) - Whole-value equality: same type, shape and contents; returns one boolean
(as <type: sym, e.g. 'i64> <value: any>) - Cast value to another type; type names, upper or lower case: B8 U8 I16 I32 I64 F32 F64 DATE TIME TIMESTAMP TIMESPAN SYM STR GUID
(type <x: any>) - Get the type name of a value; a function value answers `UNARY`, `BINARY`, `VARY` or `LAMBDA`
(nil? <x: any>) - Test for null; element-wise over vectors and lists (a `B8` per element), the same in and out of queries
(key <x: dict or table>) - Get column names (table) or keys (dict)
(value <x: dict or table>) - Get column data (table) or values (dict)
(cols <t: table>) - Get table column names
(meta <t: table>) - Table metadata as a dict: its type and its column count
(fkeys <t: table>) - Inspect linked-column metadata as `column -> target table`
(ungroup <t: grouped table>) - Flatten a grouped table's nested list columns into one row per element
(row <t: table> <index: int>) - Extract single row from table as dict
(dict <keys: vector> <values: vector or list>) - Create dictionary from evaluated keys and values vectors
(remove <d: dict> <key>) - Remove key from dictionary
(unify <a: dict or table> <b: dict or table>) - A two-element list of both values, as given (no merge, no type coercion)
(union-all <a: table> <b: table>) - Concatenate two tables (all rows, no dedup). A parted operand (`.db.parted.get`) is read into memory first: the result is a plain table, and the partition key becomes a column
(table <names: sym vector> <columns: list of vectors>) - Create table from column names and list of vectors
(xasc <t: table> <columns: sym or sym vector>) - Sort table ascending by column(s)
(xdesc <t: table> <columns: sym or sym vector>) - Sort table descending by column(s)
(xgroup <t: table> <columns: sym or sym vector>) - Group rows by column value(s), returning dict key -> table slice
(xkey <t: table> <columns: sym or sym vector>) - Build a dict keyed by unique column value(s), with row dict values for remaining columns
(xcol <t: table> <names: sym vector, one per column>) - Rename all table columns; names must match column count
(xcols <t: table> <columns: sym vector>) - Project/reorder named columns
(split <text: str or sym> <delimiter: str>) - Split string by delimiter into a list of strings; a string or symbol vector, or a list of string or symbol atoms, splits each element into its own list
(like <text: str, sym or a vector of them> <pattern: str with * and ?, or a str vector row by row>) - Glob-style pattern match: `*` any run, `?` one character, `[abc]`, `[a-z]` or `[!abc]` a character class
(str-find <text: str, sym or a vector of them> <pattern: str or sym>) - First byte index of a literal substring (no wildcards; see `like`); `0Nl` when absent
(str-join <items: str or sym atom, vector or list> <delimiter: str or sym>) - Join string/symbol atoms, vectors, or lists with a delimiter
(strlen <x: str or sym>) - Length of each string. `""` is the STR/SYM null: `strlen` maps it to a null length, `sum` and `avg` skip it, and the `avg` of an all-empty group is null
(sym-name <ids: i64 atom or I64 vector>) - Resolve integer sym IDs to symbols (passthrough for sym atoms)
(trunc <unit: sym, one of year quarter month week day hour minute second> <x: date, time or timestamp>) - Floor a DATE, TIME or TIMESTAMP (atom or vector) to the start of the calendar or clock unit that holds it; weeks start on Monday
(date <x: date, timestamp or 0>) - Current date, or the date of a DATE or TIMESTAMP (atom or vector); answers a DATE
(time <x: time, timestamp or 0>) - Current wall-clock time (millisecond resolution), or the time of day of a TIME or TIMESTAMP (atom or vector); answers a TIME
(yyyy <x: date, time or timestamp>) - Year of a date or timestamp
(mm <x: date, time or timestamp>) - Month (1 to 12) of a date or timestamp
(dd <x: date, time or timestamp>) - Day of the month (1 to 31) of a date or timestamp
(dow <x: date, time or timestamp>) - Day of the week (Monday 1 to Sunday 7) of a date or timestamp
(doy <x: date, time or timestamp>) - Day of the year (1 to 366) of a date or timestamp
(hh <x: date, time or timestamp>) - Hour (0 to 23) of a time or timestamp
(minute <x: date, time or timestamp>) - Minute (0 to 59) of a time or timestamp
(ss <x: date, time or timestamp>) - Second (0 to 59) of a time or timestamp
(parse <source: str>) - Parse a string into a Rayfall expression tree
(read <path: str>) - Read file contents as string, to EOF
(read-bytes <path: str>) - Read file contents as a `U8` byte vector, to EOF
(write <path: str> <content: str>) - Write a string to a file
(write-bytes <path: str> <bytes: U8 vector>) - Write a `U8` byte vector to a file
(exit <code: int>) - Exit the process with status code
(ser <x: any>) - Serialize any value to binary format (byte vector)
(de <bytes: U8 vector>) - Deserialize from binary format back to value; a list holding an error value (built in C, never in Rayfall, where a caught error is a dict) reads back as its first error
(raise <message: str>) - Throw an error with message
(dl-eval <program: dl-program>) - Evaluate program to fixpoint (semi-naive iteration)
(dl-free <program: dl-program>) - Free a Datalog program; `true`, or `false` for one already freed
(dl-stratify <program: dl-program>) - Compute strata for the program (required before eval)
(dl-query <program: dl-program> <relation: sym>) - Query a derived or base relation by name
(dl-provenance <program: dl-program> <relation: sym>) - Reserved provenance hook; currently returns `domain: not available`
(flip <x: numeric vector or non-empty list of numeric rows>) - Transpose of a matrix; rows of one type keep it, mixed rows widen to F64
(gram <x: numeric vector or non-empty list of numeric rows>) - `x mmu flip x` without forming the transpose; symmetric, computed on the upper triangle
(inv <x: numeric vector or non-empty list of numeric rows>) - Inverse of a square matrix
(norm <x: numeric vector (f32, f64, i32 or i64), or a list of them>) - Euclidean (L2) norm of a numeric vector, or of each vector in a list
(lower <x: str or sym, atom or vector>) - Lowercase string or symbol atoms/vectors
(upper <x: str or sym, atom or vector>) - Uppercase string or symbol atoms/vectors
(trim <x: str or sym, atom or vector>) - Strip leading/trailing whitespace
(map <fn: fn> <x: vector or list>) or (map <fn: fn> <val: any> <x: vector or list>) - `(map f v)` applies `f` to each element of `v`; `(map f val v)` calls `f(val, elem)` for each element, passing `val` whole each time
(pmap <fn: fn> <x: vector or list>) or (pmap <fn: fn> <val: any> <x: vector or list>) - `map` with the calls run in parallel on the pool's workers when the function is proven pure and the calls are worth it; the same result, result types, error and 2 or 3 arguments as `map`
(map-left <fn: fn> <left: any> <right: any>) - Map each element of the left over the whole right
(map-right <fn: fn> <left: any> <right: any>) - Map the whole left over each element of the right
(apply <fn: fn> <left: vector or list> <right: vector or list>) - `(apply f a b)` calls `f` on the elements of two collections taken in step, `f(a_0, b_0)`, `f(a_1, b_1)`, ...; the result is as long as the shorter one
(fold <fn: fn> <init: any> <x: vector or list>) or (fold <fn: fn> <x: vector or list>) - Reduce with a function, from an initial value or else the first element
(fold-left <fn: fn> <init: any> <x: vector or list>) or (fold-left <fn: fn> <x: vector or list>) - Left-associative fold
(fold-right <fn: fn> <init: any> <x: vector or list>) or (fold-right <fn: fn> <x: vector or list>) - Right-associative fold
(fold-while <pred: fn> <fn: fn> <init: any> <x: vector or list>) - Fold that stops when the accumulator fails pred
(scan <fn: fn> <x: vector or list>) - Running fold (all intermediate results)
(scan-left <fn: fn> <x: vector or list>) - Left-to-right running fold
(scan-right <fn: fn> <x: vector or list>) - Right-to-left running fold (returns a list)
(prior <fn: fn> <x: vector or list>) - Apply a binary fn to each element and its predecessor (first paired with itself)
(if <cond: bool or bool vector> <then> [<cond> <then> ...] [<else>]) - Conditional: (if c1 r1 c2 r2 ... else?) — first truthy condition wins
(while <cond: bool> <body>...) - Iterate while cond is truthy; returns null
(times <n: int> <body>...) or (times [<name: sym> <n: int>] <body>...) - Run body exactly n times (count evaluated once); `(times [i n] ...)` binds `i` to 0..n-1, one per pass (at the top level a global, refused for a restricted caller); returns null
(fn <params: sym vector> <body>...) - Create lambda function
(quote <x: any>) - Return argument unevaluated; a bare name yields a literal symbol (`(quote x)` ≡ `'x`)
(return [<x: any>]) - Early return from the enclosing lambda; with no argument it returns null
(alter <name: quoted sym> <op: fn or sym> <arg: any>...) - Amend a named local or global binding and return its name
(modify <t: table> <column: sym> <fn: fn>) - Functional table update (returns new table)
(pivot <t: table> <index: sym> <pivot: sym> <value: sym> <agg: fn>) - Pivot table — reshape long to wide format
(insert <target: a table, list or vector, or the quoted name of one> <value: row or values>) or (insert <target: list or vector, or the quoted name of one> <index: i64 atom or I64 vector> <value: any>) or (insert <target: parted table, or the quoted name of one> <partition-key: atom> <rows: list, table or dict>) - Append rows, or grow a parted table's in-memory live tail with an explicit partition key
(upsert <t: table> <key: sym or sym vector> <row: dict>) - Insert or update flat-table rows by key match (target, key, row); a null key matches a null-keyed row for every key type, and a key value the key column cannot hold is a `domain` error
(select <query: dict with from:, and optionally by:, where:, take:, and named columns>) - Query table with optional filter, projection, grouping, and aggregation
(update <query: dict with from:, and optionally by:, where:, and named columns>) - Add or modify columns: `{from: 't …}` updates the named table in place, `{from: t …}` returns a new table
(window <query: dict with from:, part:, asc:, desc:, frame: and funcs:>) - Partitioned window query
(inner-join <keys: sym vector> <left: table> <right: table>) - Inner join — only matching rows from both sides
(left-join <keys: sym vector> <left: table> <right: table>) - Left join — all left rows, unmatched filled with null. Keys are a symbol list
(full-join <keys: sym vector> <left: table> <right: table>) - Full outer join — all rows from both sides, unmatched columns filled with null
(anti-join <keys: sym vector> <left: table> <right: table>) - Anti-semi-join — left rows with no right match
(semi-mask <keys: sym vector> <left: table> <right: table>) - Boolean vector over left rows — true where the row has a right match
(anti-mask <keys: sym vector> <left: table> <right: table>) - Boolean vector over left rows — true where the row has no right match
(asof-join <keys: sym vector, the last one the time key> <left: table> <right: table>) - As-of join — match most recent preceding value. Keys come first, last key is the time key
(window-join <keys: sym vector, the last one the time key> <intervals> <left: table> <right: table> <aggs: dict>) - Window join — `[eq-keys... time-key]`, intervals, left, right, agg dict
(window-join1 <keys: sym vector, the last one the time key> <intervals> <left: table> <right: table> <aggs: dict>) - Window join variant (strict window, no prevailing quote)
(let <name: sym> <value: any>) - Bind value to local variable (lexical scope); at the top level it binds a global, refused for a restricted caller
(set <name: sym> <value: any>) - Bind value to global variable
(try <expr> <handler: fn of the error, or a fallback value>) - Error handling: (try expr handler-fn-or-fallback-value); the handler gets the raised value, or `{code msg}` for an engine error (`usage` when it is about a builtin's call, `trace`, its frames, when it was raised inside a function, `remote`, the frames of a server it came back from)
(eval <expr: a parsed expression>) - Evaluate a parsed Rayfall expression
(load <path: str>) - Load and evaluate a Rayfall script file. A relative path is tried against the working directory, then below `RAYFORCE_HOME` when set; absolute paths are used as given; a failure names every path tried
(rc <x: any>) - Get reference count of an object
(resolve <name: sym> ...) - Resolve a symbol in the current scope
(rule <head: (name ?var ...)> <body: clause>...) - Define a Datalog rule (head + body clauses)
(env <ignored: any, usually 0>) - List all global environment bindings
(read-value <text: str> [<limits: dict>]) - Reads one value from data text without evaluating anything; an optional dict overrides the limits
(read-limits) - The default limits of `read-value`, as a dict
(format <template: str, each % marks a value> <value: any>...) - Format value to string (% as placeholder)
(delete <query: dict with from: and where:>) - Remove the rows a predicate matches: `{from: 't where: p}` removes them in place, `{from: t where: p}` returns a new table. Both clauses are required
(del <name: quoted sym or dotted path>) - Unbind one variable or dotted-path leaf and return `0`; deleting the last leaf of a dotted path removes the intermediate dicts too. Extra arguments raise `arity`
(replace <text: str or sym> <from: str or sym> <to: str or sym>) - Replace all occurrences of a string/symbol atom. An empty `to` deletes each match; an empty `from` matches nothing and returns the input
(substr <text: str or sym> <start: number, or I64/I32/F64 vector> <length: number, or I64/I32/F64 vector>) - Substring by 1-based start and length; 0 clamps to start
(datoms) - Create an empty EAV table
(assert-fact <db: datoms table> <entity> <attr: sym> <value>) - Append a triple (e, a, v) to the EAV table
(retract-fact <db: datoms table> <entity> <attr: sym> <value>) - Remove a triple from the EAV table
(scan-eav <db: datoms table> <attr: sym> [<options>]) - Query EAV by attribute, returns (e, v) table
(pull <db: datoms table> <entity> [<attrs: sym vector>]) - Entity-centric retrieval — returns all attributes as dict
(dl-program) - Create an empty Datalog program
(dl-add-edb <program: dl-program> <name: sym> <table: table> <arity: int>) - Register a base relation (table + arity)
(query <db: datoms table> (find <vars>...) (where <clauses>...) [(rules ...)]) - Compile and execute a Datalog query against EAV store
(repr <x: any> [<max-bytes: int>]) - `(repr v)` writes `v` as Rayfall text that reads back to the same value
(timeit <expr>) - Evaluate an expression and return the elapsed time in milliseconds
(do <expr>...) - Sequential execution, returns last value
(list <x: any>...) - A list of its arguments, of any types
(enlist <x: any>...) - Wrap value(s) in a vector (list of atoms)
(print <x: any>...) or (print <template: str, each % marks a value> <value: any>...) - Print value without newline
(println <x: any>...) or (println <template: str, each % marks a value> <value: any>...) - Print values with newline
(show <x: any>...) - Pretty-print a value (tables formatted)
(and <a: bool or num> <b: bool or num> ...) - Logical AND; element-wise on vectors and lists, each element by its truthiness (zero, null and NaN are false), in a query too (lengths must match)
(or <a: bool or num> <b: bool or num> ...) - Logical OR; element-wise on vectors and lists, each element by its truthiness, in a query too (lengths must match)
