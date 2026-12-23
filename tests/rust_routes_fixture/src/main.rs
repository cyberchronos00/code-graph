use axum::{middleware, routing::{get, post}, Router};

mod admin;
mod handlers;

const PORT_VAR: &str = "APP_PORT";

#[tokio::main]
async fn main() {
    let port = std::env::var(PORT_VAR).unwrap_or_else(|_| "3000".into());
    let app = Router::new()
        .route("/health", get(handlers::health))
        .route("/items", get(handlers::list_items).post(handlers::create_item))
        .route("/items/:id", post(handlers::update_item))
        .route("/me", get(handlers::me))
        .route_layer(middleware::from_fn(handlers::require_auth));
    #[cfg(feature = "admin")]
    let app = app.nest("/admin", admin::router());
    serve(app, &port).await;
    actix_app();
}

fn actix_app() {
    use actix_web::{web, App};
    let _app = App::new()
        .wrap(handlers::Auth)
        .route("/actix/secret", web::get().to(handlers::actix_secret))
        .guard(handlers::auth_guard);
}

async fn serve(_app: Router, _port: &str) {}
