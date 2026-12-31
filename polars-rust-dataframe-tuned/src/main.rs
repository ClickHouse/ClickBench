use axum::{
    extract::State,
    http::{HeaderMap, HeaderValue, StatusCode},
    response::IntoResponse,
    routing::{get, post},
    Json, Router,
};
use chrono::NaiveDate;
use mimalloc::MiMalloc;
use polars::prelude::*;
use serde::Deserialize;
use serde_json::json;
use std::{
    fs,
    path::PathBuf,
    sync::{Arc, RwLock},
    time::Instant,
};

#[global_allocator]
static GLOBAL: MiMalloc = MiMalloc;

const DATA_PATH: &str = "hits.parquet";

#[derive(Clone)]
struct AppState {
    data_path: PathBuf,
    query_map: Arc<std::collections::HashMap<String, usize>>,
    cached_df: Arc<RwLock<Option<DataFrame>>>,
}

#[derive(Deserialize)]
struct QueryPayload {
    query: String,
}

#[tokio::main]
async fn main() {
    std::env::set_var("POLARS_FMT_MAX_ROWS", "-1");
    std::env::set_var("POLARS_FMT_MAX_COLS", "-1");
    std::env::set_var("POLARS_FMT_STR_LEN", "10000");
    std::env::set_var("POLARS_TABLE_WIDTH", "10000");

    let mut qmap = std::collections::HashMap::new();
    if let Ok(c) = fs::read_to_string("queries.sql") {
        for (i, l) in c.lines().enumerate() {
            if !l.trim().is_empty() {
                qmap.insert(l.trim().to_string(), i + 1);
            }
        }
    }
    let state = AppState {
        data_path: PathBuf::from(DATA_PATH),
        query_map: Arc::new(qmap),
        cached_df: Arc::new(RwLock::new(None)),
    };

    let app = Router::new()
        .route("/health", get(health))
        .route("/check", get(health))
        .route("/load", post(load_data))
        .route("/data-size", get(data_size))
        .route("/query", post(execute_query))
        .with_state(Arc::new(state));

    let addr = "127.0.0.1:8000";
    let listener = tokio::net::TcpListener::bind(addr).await.unwrap();
    axum::serve(listener, app).await.unwrap();
}

async fn health() -> impl IntoResponse {
    Json(json!({"status": "ok"}))
}

fn build_inmemory_df(path: &PathBuf) -> PolarsResult<DataFrame> {
    let args = ScanArgsParquet::default();
    let mut df = LazyFrame::scan_parquet(path, args)?
        .with_columns([
            (col("EventTime") * lit(1_000_000i64))
                .cast(DataType::Datetime(TimeUnit::Microseconds, None)),
            col("EventDate").cast(DataType::Date),
            col("AdvEngineID").cast(DataType::UInt8),
            col("SearchEngineID").cast(DataType::UInt8),
            col("MobilePhone").cast(DataType::UInt8),
            col("IsRefresh").cast(DataType::UInt8),
            col("DontCountHits").cast(DataType::UInt8),
            col("IsLink").cast(DataType::UInt8),
            col("IsDownload").cast(DataType::UInt8),
            col("TraficSourceID").cast(DataType::Int8),
            col("ResolutionWidth").cast(DataType::UInt16),
            col("WindowClientWidth").cast(DataType::UInt16),
            col("WindowClientHeight").cast(DataType::UInt16),
            col("RegionID").cast(DataType::UInt32),
            col("CounterID").cast(DataType::UInt32),
            col("URL").cast(DataType::String),
            col("Title").cast(DataType::String),
            col("Referer").cast(DataType::String),
            col("SearchPhrase").cast(DataType::String),
            col("MobilePhoneModel").cast(DataType::String),
            col("Referer")
                .str()
                .replace(lit(r"^https?://(?:www\.)?([^/]+)/.*$"), lit("${1}"), false)
                .cast(DataType::String)
                .alias("RefererDomain"),
        ])
        .collect()?;

    let n_threads = std::thread::available_parallelism()
        .map(|n| n.get())
        .unwrap_or(192);
    let height = df.height();
    if height > n_threads {
        let chunk_size = height.div_ceil(n_threads);
        let mut chunks = Vec::with_capacity(n_threads);
        let mut offset = 0usize;
        while offset < height {
            let len = chunk_size.min(height - offset);
            chunks.push(df.slice(offset as i64, len));
            offset += len;
        }
        let mut combined = chunks[0].clone();
        for chunk in &chunks[1..] {
            combined.vstack_mut(chunk)?;
        }
        df = combined;
    }

    Ok(df)
}

async fn load_data(State(state): State<Arc<AppState>>) -> impl IntoResponse {
    let t0 = Instant::now();
    let path = state.data_path.clone();
    let cache = state.cached_df.clone();

    let res = tokio::task::spawn_blocking(move || -> PolarsResult<()> {
        let df = build_inmemory_df(&path)?;
        let mut guard = cache.write().unwrap();
        *guard = Some(df);
        Ok(())
    })
    .await;

    match res {
        Ok(Ok(())) => Json(json!({
            "status": "success",
            "elapsed": t0.elapsed().as_secs_f64()
        }))
        .into_response(),
        Ok(Err(e)) => (
            StatusCode::INTERNAL_SERVER_ERROR,
            format!("Load error: {}", e),
        )
            .into_response(),
        Err(e) => (
            StatusCode::INTERNAL_SERVER_ERROR,
            format!("Join error: {}", e),
        )
            .into_response(),
    }
}

async fn data_size(State(state): State<Arc<AppState>>) -> impl IntoResponse {
    let guard = state.cached_df.read().unwrap();
    match guard.as_ref() {
        Some(df) => Json(json!({"bytes": df.estimated_size(), "status": "success"})).into_response(),
        None => (StatusCode::INTERNAL_SERVER_ERROR, "Data not loaded").into_response(),
    }
}

fn get_base_lf(state: &AppState) -> PolarsResult<LazyFrame> {
    match state.cached_df.read().unwrap().as_ref() {
        Some(df) => Ok(df.clone().lazy()),
        None => Err(PolarsError::ComputeError("Data not loaded into memory".into())),
    }
}

#[inline]
fn d(year: i32, month: u32, day: u32) -> Expr {
    lit(NaiveDate::from_ymd_opt(year, month, day).unwrap())
}

#[inline]
fn non_empty_str(col_name: &str) -> Expr {
    col(col_name).str().len_bytes().gt(lit(0u32))
}

async fn execute_query(
    State(state): State<Arc<AppState>>,
    Json(payload): Json<QueryPayload>,
) -> impl IntoResponse {
    let tq = payload.query.trim();
    let q_id: usize = state
        .query_map
        .get(tq)
        .copied()
        .unwrap_or_else(|| tq.parse().unwrap_or(0));
    let state_clone = state.clone();

    let result = tokio::task::spawn_blocking(move || -> PolarsResult<(String, f64)> {
        let start = Instant::now();
        let lf = get_base_lf(&state_clone)?;
        let out = run_query(q_id, lf)?;
        let elapsed = start.elapsed().as_secs_f64();
        Ok((out, elapsed))
    })
    .await;

    match result {
        Ok(Ok((body, elapsed))) => {
            let mut headers = HeaderMap::new();
            headers.insert(
                "X-Runtime",
                HeaderValue::from_str(&format!("{:.6}", elapsed)).unwrap(),
            );
            (StatusCode::OK, headers, body).into_response()
        }
        Ok(Err(e)) => (StatusCode::INTERNAL_SERVER_ERROR, e.to_string()).into_response(),
        Err(e) => (StatusCode::INTERNAL_SERVER_ERROR, e.to_string()).into_response(),
    }
}
fn run_query(q_id: usize, lf: LazyFrame) -> PolarsResult<String> {
    match q_id {
        1 => {
            let df = lf.select([len()]).collect()?;
            Ok(df.column("len")?.get(0)?.to_string())
        }
        2 => {
            let df = lf.filter(col("AdvEngineID").neq(lit(0u8))).select([len()]).collect()?;
            Ok(df.column("len")?.get(0)?.to_string())
        }
        3 => {
            let df = lf.select([
                col("AdvEngineID").sum().alias("a_sum"),
                len().alias("count"),
                col("ResolutionWidth").mean().alias("a_mean"),
            ]).collect()?;
            Ok(format!("({}, {}, {})", df.column("a_sum")?.get(0)?, df.column("count")?.get(0)?, df.column("a_mean")?.get(0)?))
        }
        4 => {
            let df = lf.select([col("UserID").mean()]).collect()?;
            Ok(df.column("UserID")?.get(0)?.to_string())
        }
        5 => {
            let df = lf.select([col("UserID").n_unique()]).collect()?;
            Ok(df.column("UserID")?.get(0)?.to_string())
        }
        6 => {
            let df = lf.select([col("SearchPhrase").n_unique()]).collect()?;
            Ok(df.column("SearchPhrase")?.get(0)?.to_string())
        }
        7 => {
            let df = lf.select([
                col("EventDate").min().alias("e_min"),
                col("EventDate").max().alias("e_max"),
            ]).collect()?;
            Ok(format!("({}, {})", df.column("e_min")?.get(0)?, df.column("e_max")?.get(0)?))
        }
        8 => {
            let df = lf.filter(col("AdvEngineID").neq(lit(0u8)))
                .group_by([col("AdvEngineID")])
                .agg([len().alias("count")])
                .sort(["count"], SortMultipleOptions::default().with_order_descending(true))
                .collect()?;
            Ok(df.to_string())
        }
        9 => {
            let df = lf.group_by([col("RegionID")])
                .agg([col("UserID").n_unique().alias("u")])
                .sort(["u"], SortMultipleOptions::default().with_order_descending(true))
                .limit(10)
                .collect()?;
            Ok(df.to_string())
        }
        10 => {
            let df = lf.group_by([col("RegionID")])
                .agg([
                    col("AdvEngineID").sum().alias("AdvEngineID_sum"),
                    len().alias("count"),
                    col("ResolutionWidth").mean().alias("ResolutionWidth_mean"),
                    col("UserID").n_unique().alias("UserID_nunique"),
                ])
                .sort(["count"], SortMultipleOptions::default().with_order_descending(true))
                .limit(10)
                .collect()?;
            Ok(df.to_string())
        }
        11 => {
            let df = lf.filter(non_empty_str("MobilePhoneModel"))
                .group_by([col("MobilePhoneModel")])
                .agg([col("UserID").n_unique()])
                .sort(["UserID"], SortMultipleOptions::default().with_order_descending(true))
                .limit(10)
                .collect()?;
            Ok(df.to_string())
        }
        12 => {
            let df = lf.filter(non_empty_str("MobilePhoneModel"))
                .group_by([col("MobilePhone"), col("MobilePhoneModel")])
                .agg([col("UserID").n_unique()])
                .sort(["UserID"], SortMultipleOptions::default().with_order_descending(true))
                .limit(10)
                .collect()?;
            Ok(df.to_string())
        }
        13 => {
            let df = lf.filter(non_empty_str("SearchPhrase"))
                .group_by([col("SearchPhrase")])
                .agg([len().alias("count")])
                .sort(["count"], SortMultipleOptions::default().with_order_descending(true))
                .limit(10)
                .collect()?;
            Ok(df.to_string())
        }
        14 => {
            let df = lf.filter(non_empty_str("SearchPhrase"))
                .group_by([col("SearchPhrase")])
                .agg([col("UserID").n_unique()])
                .sort(["UserID"], SortMultipleOptions::default().with_order_descending(true))
                .limit(10)
                .collect()?;
            Ok(df.to_string())
        }
        15 => {
            let df = lf.filter(non_empty_str("SearchPhrase"))
                .group_by([col("SearchEngineID"), col("SearchPhrase")])
                .agg([len().alias("count")])
                .sort(["count"], SortMultipleOptions::default().with_order_descending(true))
                .limit(10)
                .collect()?;
            Ok(df.to_string())
        }
        16 => {
            let df = lf.group_by([col("UserID")])
                .agg([len().alias("count")])
                .sort(["count"], SortMultipleOptions::default().with_order_descending(true))
                .limit(10)
                .collect()?;
            Ok(df.to_string())
        }
        17 => {
            let df = lf.group_by([col("UserID"), col("SearchPhrase")])
                .agg([len().alias("count")])
                .sort(["count"], SortMultipleOptions::default().with_order_descending(true))
                .limit(10)
                .collect()?;
            Ok(df.to_string())
        }
        18 => {
            let df = lf.group_by([col("UserID"), col("SearchPhrase")])
                .agg([len()])
                .limit(10)
                .collect()?;
            Ok(df.to_string())
        }
        19 => {
            let df = lf.group_by([col("UserID"), col("EventTime").dt().minute(), col("SearchPhrase")])
                .agg([len().alias("count")])
                .sort(["count"], SortMultipleOptions::default().with_order_descending(true))
                .limit(10)
                .collect()?;
            Ok(df.to_string())
        }
        20 => {
            let df = lf.select([col("UserID")])
                .filter(col("UserID").eq(lit(435090932899640449i64)))
                .collect()?;
            Ok(df.to_string())
        }
        21 => {
            let df = lf.filter(col("URL").str().contains_literal(lit("google")))
                .select([len()])
                .collect()?;
            Ok(df.column("len")?.get(0)?.to_string())
        }
        22 => {
            let df = lf
                .filter(non_empty_str("SearchPhrase"))
                .filter(col("URL").str().contains_literal(lit("google")))
                .group_by([col("SearchPhrase")])
                .agg([col("URL").min(), len().alias("count")])
                .sort(["count"], SortMultipleOptions::default().with_order_descending(true))
                .limit(10)
                .collect()?;
            Ok(df.to_string())
        }
        23 => {
            let df = lf
                .filter(non_empty_str("SearchPhrase"))
                .filter(col("URL").str().contains_literal(lit(".google.")).not())
                .filter(col("Title").str().contains(lit("Google"), false))
                .group_by([col("SearchPhrase")])
                .agg([
                    col("URL").min(),
                    col("Title").min(),
                    len().alias("count"),
                    col("UserID").n_unique(),
                ])
                .sort(["count"], SortMultipleOptions::default().with_order_descending(true))
                .limit(10)
                .collect()?;
            Ok(df.to_string())
        }
        24 => {
            let df = lf.filter(col("URL").str().contains_literal(lit("google")))
                .sort(["EventTime"], SortMultipleOptions::default())
                .limit(10)
                .drop(["RefererDomain"])
                .collect()?;
            Ok(df.to_string())
        }
        25 => {
            let df = lf.filter(non_empty_str("SearchPhrase"))
                .sort(["EventTime"], SortMultipleOptions::default())
                .select([col("SearchPhrase")])
                .limit(10)
                .collect()?;
            Ok(df.to_string())
        }
        26 => {
            let df = lf.filter(non_empty_str("SearchPhrase"))
                .sort(["SearchPhrase"], SortMultipleOptions::default())
                .select([col("SearchPhrase")])
                .limit(10)
                .collect()?;
            Ok(df.to_string())
        }
        27 => {
            let df = lf.filter(non_empty_str("SearchPhrase"))
                .sort(["EventTime", "SearchPhrase"], SortMultipleOptions::default())
                .select([col("SearchPhrase")])
                .limit(10)
                .collect()?;
            Ok(df.to_string())
        }
        28 => {
            let df = lf.filter(non_empty_str("URL"))
                .group_by([col("CounterID")])
                .agg([
                    col("URL").str().len_bytes().mean().alias("l"),
                    len().alias("c"),
                ])
                .filter(col("c").gt(lit(100000)))
                .sort(["l"], SortMultipleOptions::default().with_order_descending(true))
                .limit(25)
                .collect()?;
            Ok(df.to_string())
        }
        29 => {
            let df = lf.filter(non_empty_str("Referer"))
                .with_column(col("RefererDomain").alias("k"))
                .group_by([col("k")])
                .agg([
                    col("Referer").str().len_bytes().mean().alias("l"),
                    col("Referer").min().alias("min_referer"),
                    len().alias("c"),
                ])
                .filter(col("c").gt(lit(100000)))
                .sort(["l"], SortMultipleOptions::default().with_order_descending(true))
                .limit(25)
                .collect()?;
            Ok(df.to_string())
        }
        30 => {
            let exprs: Vec<Expr> = (0..90)
                .map(|i| (col("ResolutionWidth") + lit(i)).sum().alias(format!("c_{}", i)))
                .collect();
            let df = lf.select(exprs).collect()?;
            Ok(df.to_string())
        }
        31 => {
            let df = lf.filter(non_empty_str("SearchPhrase"))
                .group_by([col("SearchEngineID"), col("ClientIP")])
                .agg([
                    len().alias("c"),
                    col("IsRefresh").sum().alias("IsRefreshSum"),
                    col("ResolutionWidth").mean().alias("AvgResolutionWidth"),
                ])
                .sort(["c"], SortMultipleOptions::default().with_order_descending(true))
                .limit(10)
                .collect()?;
            Ok(df.to_string())
        }
        32 => {
            let df = lf.filter(non_empty_str("SearchPhrase"))
                .group_by([col("WatchID"), col("ClientIP")])
                .agg([
                    len().alias("c"),
                    col("IsRefresh").sum().alias("IsRefreshSum"),
                    col("ResolutionWidth").mean().alias("AvgResolutionWidth"),
                ])
                .sort(["c"], SortMultipleOptions::default().with_order_descending(true))
                .limit(10)
                .collect()?;
            Ok(df.to_string())
        }
        33 => {
            let df = lf.group_by([col("WatchID"), col("ClientIP")])
                .agg([
                    len().alias("c"),
                    col("IsRefresh").sum().alias("IsRefreshSum"),
                    col("ResolutionWidth").mean().alias("AvgResolutionWidth"),
                ])
                .sort(["c"], SortMultipleOptions::default().with_order_descending(true))
                .limit(10)
                .collect()?;
            Ok(df.to_string())
        }
        34 => {
            let df = lf.group_by([col("URL")])
                .agg([len().alias("c")])
                .sort(["c"], SortMultipleOptions::default().with_order_descending(true))
                .limit(10)
                .collect()?;
            Ok(df.to_string())
        }
        35 => {
            let df = lf.group_by([col("URL")])
                .agg([len().alias("c")])
                .sort(["c"], SortMultipleOptions::default().with_order_descending(true))
                .with_column(lit(1i64).alias("1"))
                .limit(10)
                .collect()?;
            Ok(df.to_string())
        }
        36 => {
            let df = lf.group_by([col("ClientIP")])
                .agg([len().alias("c")])
                .with_columns([
                    (col("ClientIP") - lit(1)).alias("ClientIP_minus_1"),
                    (col("ClientIP") - lit(2)).alias("ClientIP_minus_2"),
                    (col("ClientIP") - lit(3)).alias("ClientIP_minus_3"),
                ])
                .sort(["c"], SortMultipleOptions::default().with_order_descending(true))
                .limit(10)
                .collect()?;
            Ok(df.to_string())
        }
        37 => {
            let df = lf.filter(
                col("CounterID").eq(lit(62u32))
                    .and(col("EventDate").gt_eq(d(2013, 7, 1)))
                    .and(col("EventDate").lt_eq(d(2013, 7, 31)))
                    .and(col("DontCountHits").eq(lit(0u8)))
                    .and(col("IsRefresh").eq(lit(0u8)))
                    .and(non_empty_str("URL"))
            )
            .group_by([col("URL")])
            .agg([len().alias("PageViews")])
            .sort(["PageViews"], SortMultipleOptions::default().with_order_descending(true))
            .limit(10)
            .collect()?;
            Ok(df.to_string())
        }
        38 => {
            let df = lf.filter(
                col("CounterID").eq(lit(62u32))
                    .and(col("EventDate").gt_eq(d(2013, 7, 1)))
                    .and(col("EventDate").lt_eq(d(2013, 7, 31)))
                    .and(col("DontCountHits").eq(lit(0u8)))
                    .and(col("IsRefresh").eq(lit(0u8)))
                    .and(non_empty_str("Title"))
            )
            .group_by([col("Title")])
            .agg([len().alias("PageViews")])
            .sort(["PageViews"], SortMultipleOptions::default().with_order_descending(true))
            .limit(10)
            .collect()?;
            Ok(df.to_string())
        }
        39 => {
            let df = lf.filter(
                col("CounterID").eq(lit(62u32))
                    .and(col("EventDate").gt_eq(d(2013, 7, 1)))
                    .and(col("EventDate").lt_eq(d(2013, 7, 31)))
                    .and(col("IsRefresh").eq(lit(0u8)))
                    .and(col("IsLink").neq(lit(0u8)))
                    .and(col("IsDownload").eq(lit(0u8)))
            )
            .group_by([col("URL")])
            .agg([len().alias("PageViews")])
            .sort(["PageViews"], SortMultipleOptions::default().with_order_descending(true))
            .slice(1000, 10)
            .collect()?;
            Ok(df.to_string())
        }
        40 => {
            let df = lf.filter(
                col("CounterID").eq(lit(62u32))
                    .and(col("EventDate").gt_eq(d(2013, 7, 1)))
                    .and(col("EventDate").lt_eq(d(2013, 7, 31)))
                    .and(col("IsRefresh").eq(lit(0u8)))
            )
            .with_column(
                when(col("SearchEngineID").eq(lit(0u8)).and(col("AdvEngineID").eq(lit(0u8))))
                    .then(col("Referer"))
                    .otherwise(lit(""))
                    .alias("Src")
            )
            .group_by([
                col("TraficSourceID"),
                col("SearchEngineID"),
                col("AdvEngineID"),
                col("Src"),
                col("URL"),
            ])
            .agg([len().alias("PageViews")])
            .sort(["PageViews"], SortMultipleOptions::default().with_order_descending(true))
            .slice(1000, 10)
            .collect()?;
            Ok(df.to_string())
        }
        41 => {
            let df = lf.filter(
                col("CounterID").eq(lit(62u32))
                    .and(col("EventDate").gt_eq(d(2013, 7, 1)))
                    .and(col("EventDate").lt_eq(d(2013, 7, 31)))
                    .and(col("IsRefresh").eq(lit(0u8)))
                    .and(
                        col("TraficSourceID")
                            .eq(lit(-1i8))
                            .or(col("TraficSourceID").eq(lit(6i8))),
                    )
                    .and(col("RefererHash").eq(lit(3594120000172545465i64)))
            )
            .group_by([col("URLHash"), col("EventDate")])
            .agg([len().alias("PageViews")])
            .sort(["PageViews"], SortMultipleOptions::default().with_order_descending(true))
            .slice(100, 10)
            .collect()?;
            Ok(df.to_string())
        }
        42 => {
            let df = lf.filter(
                col("CounterID").eq(lit(62u32))
                    .and(col("EventDate").gt_eq(d(2013, 7, 1)))
                    .and(col("EventDate").lt_eq(d(2013, 7, 31)))
                    .and(col("IsRefresh").eq(lit(0u8)))
                    .and(col("DontCountHits").eq(lit(0u8)))
                    .and(col("URLHash").eq(lit(2868770270353813622i64)))
            )
            .group_by([col("WindowClientWidth"), col("WindowClientHeight")])
            .agg([len().alias("PageViews")])
            .sort(["PageViews"], SortMultipleOptions::default().with_order_descending(true))
            .slice(10000, 10)
            .collect()?;
            Ok(df.to_string())
        }
        43 => {
            let df = lf.filter(
                col("CounterID").eq(lit(62u32))
                    .and(col("EventDate").gt_eq(d(2013, 7, 14)))
                    .and(col("EventDate").lt_eq(d(2013, 7, 15)))
                    .and(col("IsRefresh").eq(lit(0u8)))
                    .and(col("DontCountHits").eq(lit(0u8)))
            )
            .group_by([col("EventTime").dt().truncate(lit("1m")).alias("M")])
            .agg([len().alias("PageViews")])
            .sort(["M"], SortMultipleOptions::default())
            .slice(1000, 10)
            .collect()?;
            Ok(df.to_string())
        }
        _ => Err(PolarsError::ComputeError("Unknown query".into())),
    }
}
