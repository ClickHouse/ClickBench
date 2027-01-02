mod loader;
mod queries;

use axum::{
    extract::State,
    http::{HeaderMap, HeaderValue, StatusCode},
    response::IntoResponse,
    routing::{get, post},
    Json, Router,
};
use loader::{load_hits, HitTable};
use mimalloc::MiMalloc;
use serde::Deserialize;
use serde_json::json;
use std::{
    collections::HashMap,
    fs,
    path::PathBuf,
    sync::{Arc, RwLock},
    time::Instant,
};

#[global_allocator]
static GLOBAL: MiMalloc = MiMalloc;

const DATA_PATH: &str = "hits.parquet";

struct AppState {
    data_path: PathBuf,
    query_map: HashMap<String, usize>,
    table: RwLock<Option<Arc<HitTable>>>,
}

#[derive(Deserialize)]
struct QueryPayload {
    query: String,
}

#[tokio::main]
async fn main() {
    let mut qmap = HashMap::new();
    if let Ok(c) = fs::read_to_string("queries.sql") {
        for (i, l) in c.lines().enumerate() {
            if !l.trim().is_empty() {
                qmap.insert(l.trim().to_string(), i + 1);
            }
        }
    }

    let state = Arc::new(AppState {
        data_path: PathBuf::from(DATA_PATH),
        query_map: qmap,
        table: RwLock::new(None),
    });

    let app = Router::new()
        .route("/health", get(health))
        .route("/check", get(health))
        .route("/load", post(load_data))
        .route("/data-size", get(data_size))
        .route("/query", post(execute_query))
        .with_state(state);

    let listener = tokio::net::TcpListener::bind("127.0.0.1:8000")
        .await
        .unwrap();
    axum::serve(listener, app).await.unwrap();
}

async fn health() -> impl IntoResponse {
    Json(json!({"status": "ok"}))
}

async fn load_data(State(state): State<Arc<AppState>>) -> impl IntoResponse {
    let t0 = Instant::now();
    let path = state.data_path.clone();
    let state_clone = state.clone();

    let res = tokio::task::spawn_blocking(move || -> Result<(), String> {
        let table = load_hits(&path).map_err(|e| e.to_string())?;
        let mut guard = state_clone.table.write().unwrap();
        *guard = Some(Arc::new(table));
        Ok(())
    })
    .await;

    match res {
        Ok(Ok(())) => Json(json!({
            "status": "success",
            "elapsed": t0.elapsed().as_secs_f64()
        }))
        .into_response(),
        Ok(Err(e)) => (StatusCode::INTERNAL_SERVER_ERROR, format!("Load error: {}", e)).into_response(),
        Err(e) => (StatusCode::INTERNAL_SERVER_ERROR, format!("Join error: {}", e)).into_response(),
    }
}

async fn data_size(State(state): State<Arc<AppState>>) -> impl IntoResponse {
    let guard = state.table.read().unwrap();
    match guard.as_ref() {
        Some(t) => Json(json!({"bytes": t.estimated_bytes(), "status": "success"})).into_response(),
        None => (StatusCode::INTERNAL_SERVER_ERROR, "Data not loaded").into_response(),
    }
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

    let table_opt = state.table.read().unwrap().clone();
    let table = match table_opt {
        Some(t) => t,
        None => {
            return (StatusCode::INTERNAL_SERVER_ERROR, "Data not loaded into memory")
                .into_response()
        }
    };

    let result = tokio::task::spawn_blocking(move || -> Result<(String, f64), String> {
        let start = Instant::now();
        let out = queries::run_query(q_id, &table)?;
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
        Ok(Err(e)) => (StatusCode::INTERNAL_SERVER_ERROR, e).into_response(),
        Err(e) => (StatusCode::INTERNAL_SERVER_ERROR, e.to_string()).into_response(),
    }
}
