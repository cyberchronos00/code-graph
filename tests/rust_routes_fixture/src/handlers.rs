pub async fn health() -> &'static str {
    "ok"
}

pub async fn list_items() -> String {
    load_items().join(",")
}

pub async fn create_item() -> &'static str {
    "created"
}

pub async fn update_item() -> &'static str {
    "updated"
}

fn load_items() -> Vec<String> {
    vec!["a".into(), "b".into()]
}

pub struct Claims {
    pub sub: String,
}

pub struct AuthUser {
    pub id: i64,
}

pub struct Auth;

pub async fn require_auth() {}

pub async fn me(_user: AuthUser, _claims: Claims) -> &'static str {
    "me"
}

pub async fn actix_secret(_user: AuthUser) -> &'static str {
    "secret"
}

pub fn auth_guard() -> bool {
    true
}
