import SotoS3
import FirebaseMessaging

func uploadAmbient(s3: S3Client) async throws {
    _ = try await s3.putObject(.init(bucket: "media", key: "a.txt"))
}

func uploadExplicit(s3: S3Client) async throws {
    let bucket = ProcessInfo.processInfo.environment["BUCKET"]!
    _ = ProcessInfo.processInfo.environment["AWS_ACCESS_KEY_ID"]
    _ = try await s3.putObject(.init(bucket: bucket, key: "b.txt"))
}

func notifyShipped() {
    Messaging.messaging()
}
