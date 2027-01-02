# ByteVerity MDM v6.0 (`v6.0-m4.2.6`)

- **Company:** Byteverity Technologies Private Limited (registered in Noida, Uttar Pradesh, India) — https://www.byteverity.com
- **Product Website:** https://byteverity.github.io/byteverity-mdm/
- **Documentation:** https://byteverity.github.io/byteverity-mdm/docs/
- **SQL Dialect Reference:** https://byteverity.github.io/byteverity-mdm/docs/sql-reference.md
- **Pinned Release (`v6.0-m4.2.6`, `x86_64` & `arm64`):** https://github.com/byteverity/byteverity-mdm/releases/tag/v6.0-m4.2.6

Query numbers below are **1-based** (matching the line number in `queries.sql`).

## Scripts & Timing Scope

- `install` downloads `v6.0-m4.2.6` (`linux-x86_64` or `linux-arm64`) from the fixed GitHub Release URL and verifies the tarball against hardcoded SHA-256 digests embedded directly in `install` (no URL or local-tarball overrides).
- `load` compiles `hits.parquet` (or partitioned `hits_*.parquet`) directly into `/var/lib/byteverity-mdm/hits.mdm50` via `mdm60-compile` (schema inferred directly from Parquet; no `create.sql` is used), starts the server, and waits for `./check`.
- `start` launches `mdm60-server` with default/untuned settings (`--threads "$(nproc)"`; no cache overrides or custom tuning flags). `stop` sends `SIGTERM` (then `SIGKILL` if needed) and removes the Unix socket/PID file; all in-memory caches live exclusively in server RAM and are wiped on every `./stop` / restart.
- `query` is an open Python 3 script that connects directly to `/tmp/mdm_server.sock` over a Unix domain socket, sends the SQL from stdin using the 4-byte length-prefixed request frame, reads the 13-byte response header and full TSV payload, writes the result rows to stdout, and prints the elapsed wall-clock seconds to stderr using `time.monotonic()`.
  - The timer starts before the Unix-socket connection and ends after the complete response has been written and flushed to stdout. The adapter preserves field bytes and reports an error for a short response. ClickBench's default concurrent harness invokes `./query` and counts completed and failed executions externally.
- `queries.sql` matches upstream ClickHouse `queries.sql` except `LENGTH(...)` is spelled `STRLEN(...)` in Q28–Q29.

## Physical layout and dictionary selection

`mdm60-compile` writes a single columnar file (`hits.mdm50`, `1,663` stripes of up to `65,536` rows each on the 100M `hits` dataset) containing:

The sample-based planner considers a global dictionary when its estimated distinct count is at most 26,500,000 and the per-stripe distribution is suitable. The builder caps the actual dictionary at 24,000,000 distinct entries by default. Its cardinality estimate can bypass dictionary construction early when the expected count is clearly above the cap. Columns that bypass or exceed this limit use compressed direct stripes. The same SQL operates on both representations. When a column uses compressed direct stripes rather than a global dictionary, dictionary-dependent paths — the `TrigramIndex4` string index (`trigram_disk_bytes = 0`), bitset `COUNT(DISTINCT)`, and the `MDM_CR_EPOCH_IR` dictionary-predicate cache — are bypassed automatically; queries execute directly over compressed stripes using stripe zone-maps, hash-based distinct/group aggregation, and SIMD substring scans. The load script records the selected representation for each column in `/var/tmp/mdm_spill/hits-load.json`, including `gdict_kind`, `global_uniq` and `trigram_disk_bytes`. Counts and timings below are historical measurements on the original 100M data. Obfuscation changes both string cardinality and encoding.

1. **Columnar stripes and automatic global dictionaries**
   - For any integer or string column whose cardinality satisfies the planning and construction limits above ( for strings, estimated uniqueness ratio `<= 0.72` — no column names are hardcoded), `mdm60-compile` builds a sorted global dictionary (`GDict`, front-coded Zstd 4,096-entry blocks with 1,024-entry restart subblocks for strings; 4,096-entry blocks for integers) and encodes each stripe in **quotient form**: a per-stripe local dictionary `l2g[0..local_cnt-1]` (mapping local stripe codes to global dictionary IDs) plus row-level `uint8`/`uint16` local codes.
   - Columns exceeding those thresholds (e.g., `WatchID`, high-cardinality raw integers/strings) are stored as compressed raw stripes without a global dictionary.
2. **Per-Stripe Zone-Maps & Unused Load-Time Aggregates (`MDM_LOAD_AGG_SHORTCUTS=0`):**
   - Each stripe header (`ChunkCert3`) stores standard metadata used by default: row count (`elem_count`, used by **Q1** `COUNT(*)`), null count (`null_count`), and `MIN`/`MAX` zone-maps (used by **Q7** `MIN(EventDate), MAX(EventDate)` and stripe pruning on range/equality predicates).
   - `mdm60-compile` stores per-stripe `sum_i128`, `sum_f64` and `nz_count` fields and the dictionary size `num_entries` in the file. The original 100M file occupies 6,198,927,360 bytes. With the shipping default `MDM_LOAD_AGG_SHORTCUTS=0`, Q2, Q3, Q4, Q5, Q6 and Q30 each scan source stripes to compute their aggregates. The server can use stored aggregate values when an operator explicitly enables `MDM_LOAD_AGG_SHORTCUTS=1`.
3. **Automatic Sub-Block Trigram Index (`tri=79.7MB`, `"TRI4"`):**
   - Built automatically during `mdm60-compile` for every global-dictionary string column meeting the generic threshold `est_global_uniq >= 32,768` and `est_avg_str_len >= 6.0` (e.g., high-cardinality long text columns in `hits` such as `URL`, `Referer`, `Title`, `SearchPhrase` — no column names hardcoded).
   - Indexes ASCII-lowercased 3-byte trigrams at **1,024-entry global-dictionary subblock granularity** (`TrigramIndex4`), using tiered stop-trigram document-frequency caps (`<= 6.25%` of subblocks for general trigrams; `<= 44%` for pure `[a-z]{3}` alphabetic trigrams) plus a per-block 128-bit ASCII byte presence mask (`byte_mask128`).
   - **Queries using `TrigramIndex4`:** Substring `LIKE`/`ILIKE` filters on indexed string columns — specifically **Q21, Q22, Q23, and Q24** (`URL LIKE '%google%'`, `Title LIKE '%Google%'`, `URL NOT LIKE '%.google.%'`). For each pattern, the engine intersects candidate subblock posting lists, reads/decompresses only surviving dictionary subblocks, and runs exact SIMD string matching against the dictionary entries to construct the exact matching dictionary-ID bitset `gid_bits`.

## How Q5 & Q6 (`COUNT(DISTINCT)`) Execute

On the original 100M data, **Q5** (`COUNT(DISTINCT UserID)`) and **Q6** (`COUNT(DISTINCT SearchPhrase)`) read `gdict.num_entries` to size a query-local bitset. The returned count comes from the global IDs encountered in the selected stripes.

1. On every run (cold and hot), the executor allocates fresh zeroed global-ID bitsets sized to the column's dictionary (`G` bits per shard: `~2.2 MB` for `UserID`, `~0.74 MB` for `SearchPhrase`) — using up to 8 sharded bitsets on `>= 16`-vCPU non-low-RAM hosts (falling back to a single shared bitset on `< 16` vCPU or low-RAM hosts).
2. Across all `1,663` stripes in parallel, each worker fetches that stripe's quotient-encoded chunk (`fetch_col_cached` — reading from disk and decompressing on Run 1 cold, which is why Run 1 takes `~131–146 ms` on `c6a.4xlarge`, and reading from RAM block cache on Runs 2–3).
3. Because Q5 and Q6 have no `WHERE` filter (`all_pass == true`), every entry in a stripe's per-stripe local dictionary `l2g[0..local_cnt-1]` occurs in at least one row of that stripe. Rather than scanning all `65,536` row codes per stripe, each worker unions its stripe's `l2g[0..local_cnt-1]` into its shard's bitset (`__atomic_fetch_or`), then the shards are bitwise-OR merged and summed via `popcount`.
4. **Why Q5/Q6 run fast on hot runs:**
   - Iterating `sum(local_cnt)` per-stripe local dictionary entries touches far fewer integers than scanning all `100M` rows for Q2 (`AdvEngineID <> 0`), especially for heavily skewed `SearchPhrase`, and sharding the bitset reduces cross-socket L3 cache-line contention on high-core servers.

## In-Memory Caches (All RAM-Only, Wiped on `./stop` / Restart)

`mdm60-server` has **no query-result cache** and stores no final SQL results between runs. It maintains three RAM-only, MVCC-write-epoch-invalidated caches inside the server process (all start empty after `./stop` + `./start` on every cold Run 1):

| Cache | Env Flag (Default) | Cache Key | What Is Stored Between Runs | Queries in `queries.sql` That Use It |
|---|---|---|---|---|
| **1. Block & Dictionary LRU** (`StripeColCache` + `fast_str_blocks`) | Always on (bounded by `MemoryLedger`) | `(stripe_id, col_id, mode)` for stripes; `(col_id, block_id)` for dict blocks | Decompressed column stripes (quotient/raw) and decompressed 4,096-entry dictionary blocks | **Q2–Q43** on hot Runs 2–3 |
| **2a. Epoch-IR Dict-Predicate Cache** (`cr_ir_cache.get_dict_pred`) | `MDM_CR_EPOCH_IR` (`1`; disable via `MDM_CR_EPOCH_IR=0` or `MDM_CR_ALL=0`) | `(col_id, op_and_pattern, negated, mvcc_epoch)` — e.g. `col\|LIKE:%google%` | Exact matching global-dictionary ID bitset `gid_bits` (`G/8` bytes) + `match_count`, `[min_gid, max_gid]` | Dictionary `LIKE`/string-filter queries: **Q21, Q22, Q23, Q24** |
| **2b. Epoch-IR Stripe-Disposition Cache** (`cr_ir_cache.get_or_create_disp`) | `MDM_CR_EPOCH_IR` (`1`; disable via `MDM_CR_EPOCH_IR=0` or `MDM_CR_ALL=0`) | `(col_id, op, literal, mvcc_epoch)` | 2-bit per-stripe summary `{UNKNOWN, ALL_REJECT, ALL_PASS}` (`2 bits × 1,663 stripes = 416 B` per atomic filter; analogous to ClickHouse's Condition Cache) | Filtered queries: **Q2, Q8, Q11–Q15, Q20–Q29, Q31–Q32, Q37–Q43** |
| **3. Predicate-Subsumption Metadata Cache** (`cr_family_cache`) | `MDM_CR_FAMILY_CACHE` (`1`; disable via `MDM_CR_FAMILY_CACHE=0` or `MDM_CR_ALL=0`) | `(col_id, canonical_pred_sig, mvcc_epoch)` | Atomic predicate-subsumption relations on the same column (derives safe `ALL_REJECT`/`ALL_PASS` stripe skipping from prior evaluated predicates; per-stripe row bitmasks `MDM_CR_FAMILY_BITMASKS` are **`0` / off** by default) | Multi-filter & overlapping-predicate queries: **Q2, Q8, Q11–Q15, Q20–Q29, Q31–Q32, Q37–Q43** |

### What the Engine Still Computes on Run 2 & Run 3 of Q21–Q24
- On Run 1 (cold), Q21–Q24 evaluate `URL LIKE '%google%'` (and `Title LIKE '%Google%'`, `URL NOT LIKE '%.google.%'` in Q23) via `TrigramIndex4` + dictionary subblock decompression + SIMD matching, caching the resulting `gid_bits` in `MDM_CR_EPOCH_IR` (and decompressed stripes in `StripeColCache`).
- On Run 2 & Run 3 (hot), the engine skips re-scanning the global string dictionary for that exact `LIKE` pattern, **and still executes the full stripe-level and query-level pipeline from scratch**:
  - **Q21 (`COUNT(*)`):** Iterates all non-pruned stripes of `URL` (`1,663` stripes), evaluates `gid_bits.test(l2g[d])` on each stripe's local dictionary, scans row-level `codes8`/`codes16` for every mixed stripe to count matching rows, and sums across threads (`~9 ms` hot on `c6a.4xlarge`).
  - **Q22 (`GROUP BY SearchPhrase`):** Scans matching `URL` rows across all stripes, reads `SearchPhrase` (`<> ''`), builds the hash aggregation table for `COUNT(*)` and `MIN(URL)`, sorts, and applies `LIMIT 10` (`~32 ms` hot).
  - **Q23 (`Title LIKE '%Google%' AND URL NOT LIKE '%.google.%'`):** Intersects both `gid_bits` filters across all stripes' rows, reads `SearchPhrase`, `URL`, `Title`, `UserID`, computes `GROUP BY SearchPhrase`, `MIN(URL)`, `MIN(Title)`, `COUNT(*)`, `COUNT(DISTINCT UserID)`, sorts, and applies `LIMIT 10` (`~31 ms` hot).
  - **Q24 (`SELECT * ... ORDER BY EventTime LIMIT 10`):** Scans all stripes to locate matching `URL` rows, reads `EventTime` for Top-10 selection, and materializes all `105` columns for the 10 output rows (`~4 ms` hot).
- Setting `MDM_CR_ALL=0` disables both `MDM_CR_EPOCH_IR` and `MDM_CR_FAMILY_CACHE` completely, leaving only the decompressed block/stripe LRU (`StripeColCache`).

## Query deadlines and admission

The server defaults to a 600-second statement deadline, including time waiting for admission. The stock `start` script uses the binary default. `PRAGMA M4_ADMISSION_STATUS` exposes the effective `query_timeout_ms`, `max_rel_conc`, active reservations and queued waiters. `PRAGMA CR_STATS` reports `flags.load_agg_shortcuts`. The untuned default is `false`. A query deadline is recorded as a failed execution.

## Running
```bash
cd byteverity-mdm
./benchmark.sh
```

## Licence

ByteVerity MDM binaries are proprietary evaluation software by **Byteverity Technologies Private Limited** (registered in Noida, Uttar Pradesh, India; https://www.byteverity.com), governed by the [ByteVerity Software & Evaluation Licence v1.0](https://byteverity.github.io/byteverity-mdm/license.html) (summarized in [`LICENSE-BENCHMARKING.md`](./LICENSE-BENCHMARKING.md)), which covers v6.0-m4.2 maintenance releases and permits public benchmarking, external behavioral inspection, and unrestricted honest publication including criticism. All scripts and SQL files in this directory are MIT-licensed.
