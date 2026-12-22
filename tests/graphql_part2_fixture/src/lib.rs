pub struct Query;
pub struct Mutation;
pub struct Book {
    pub id: String,
}

#[async_graphql::Object]
impl Query {
    async fn books(&self) -> Vec<Book> {
        vec![]
    }

    #[graphql(name = "featuredBook")]
    async fn featured_book(&self) -> Book {
        Book { id: "1".into() }
    }
}

#[async_graphql::Object]
impl Mutation {
    async fn add_book(&self, title: String) -> Book {
        Book { id: title }
    }
}

#[async_graphql::Object]
impl Book {
    async fn author(&self) -> String {
        "a".into()
    }
}

#[juniper::graphql_object]
impl Query {
    fn ping() -> &'static str {
        "pong"
    }
}
