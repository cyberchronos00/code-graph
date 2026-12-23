use axum::extract::ws::{WebSocket, WebSocketUpgrade};
use axum::response::Response;
use axum::routing::get;
use axum::Router;
use tokio_tungstenite::connect_async;

pub fn app() -> Router {
    Router::new().route("/ws", get(ws_handler))
}

async fn ws_handler(ws: WebSocketUpgrade) -> Response {
    ws.on_upgrade(handle)
}

async fn handle(_socket: WebSocket) {}

pub async fn live() {
    let (_ws, _) = connect_async("ws://127.0.0.1:3000/ws").await.unwrap();
}

fn main() {}
