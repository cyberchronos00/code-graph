use aws_sdk_s3::Client as S3Client;
use aws_sdk_sqs::Client as SqsClient;
use aws_sdk_secretsmanager::Client as SmClient;

pub async fn upload_ambient(client: &S3Client, body: Vec<u8>) {
    client.put_object().bucket("media").key("a.txt").body(body.into()).send().await.ok();
}

pub async fn upload_explicit(body: Vec<u8>) {
    let _ = std::env::var("AWS_ACCESS_KEY_ID");
    let _ = std::env::var("AWS_SECRET_ACCESS_KEY");
    let bucket = std::env::var("BUCKET").unwrap();
    let config = aws_sdk_s3::Client::from_conf(
        aws_sdk_s3::config::Builder::new()
            .endpoint_url("http://minio.internal:9000")
            .build(),
    );
    config.put_object().bucket(bucket).key("b.txt").body(body.into()).send().await.ok();
}

pub async fn enqueue(client: &SqsClient, body: &str) {
    let q = std::env::var("QUEUE_URL").unwrap();
    client.send_message().queue_url(q).message_body(body).send().await.ok();
}

pub async fn read_secret(client: &SmClient) {
    client.get_secret_value().secret_id("prod/db").send().await.ok();
}

pub async fn chat() {
    let _ = std::env::var("OPENAI_API_KEY");
    let client = async_openai::Client::new();
    let _ = client.chat().completions();
}
