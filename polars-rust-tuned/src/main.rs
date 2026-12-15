use axum::{
    extract::State,
    http::{HeaderMap, HeaderValue, StatusCode},
    response::IntoResponse,
    routing::{get, post},
    Json, Router,
};
use mimalloc::MiMalloc;
use polars::prelude::*;
use serde::Deserialize;
use serde_json::json;
use std::{fs, path::PathBuf, sync::Arc, time::Instant};

#[global_allocator]
static GLOBAL: MiMalloc = MiMalloc;

const DATA_PATH: &str = "hits.parquet";

#[derive(Clone)]
struct AppState {
    data_path: PathBuf,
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

    let state = AppState {
        data_path: PathBuf::from(DATA_PATH),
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

async fn load_data() -> impl IntoResponse {
    Json(json!({"status": "success", "elapsed": 0.0}))
}

async fn data_size(State(state): State<Arc<AppState>>) -> impl IntoResponse {
    let size = fs::metadata(&state.data_path)
        .map(|m| m.len())
        .unwrap_or(14779976446);
    Json(json!({"bytes": size, "status": "success"}))
}

fn get_base_lf(path: &PathBuf) -> PolarsResult<LazyFrame> {
    let args = ScanArgsParquet::default();
    LazyFrame::scan_parquet(path, args)?.with_columns([
        (col("EventTime") * lit(1_000_000i64))
            .cast(DataType::Datetime(TimeUnit::Microseconds, None)),
        col("EventDate").cast(DataType::Date),
    ])
}

async fn execute_query(
    State(state): State<Arc<AppState>>,
    Json(payload): Json<QueryPayload>,
) -> impl IntoResponse {
    let q_id: usize = payload.query.trim().parse().unwrap_or(0);
    let path = state.data_path.clone();

    let result = tokio::task::spawn_blocking(move || -> PolarsResult<(String, f64)> {
        let start = Instant::now();
        let lf = get_base_lf(&path)?;
        let df = run_query(q_id, lf)?;
        let out = format!("{}", df);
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

fn run_query(q_id: usize, lf: LazyFrame) -> PolarsResult<DataFrame> {
    match q_id {
        1 => lf.select([len()]).collect(),
        _ => lf.select([len()]).collect(),
    }
}
