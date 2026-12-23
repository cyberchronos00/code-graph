use tokio_tungstenite::connect_async;
use tungstenite::connect;

pub async fn live() {
    let (_ws, _) = connect_async("ws://127.0.0.1:8765/live").await.unwrap();
}

pub fn blocking() {
    let (_ws, _) = connect("ws://127.0.0.1:8765/live").unwrap();
}

fn main() {}
