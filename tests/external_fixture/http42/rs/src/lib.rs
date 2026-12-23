pub async fn ping_stripe() {
    let _ = reqwest::get("https://api.stripe.com/v1/charges").await;
}

pub async fn ping_plain() {
    let _ = reqwest::get("http://legacy.example/status").await;
}

pub async fn ping_env() {
    let url = std::env::var("PARTNER_URL").unwrap();
    let _ = reqwest::get(url).await;
}
