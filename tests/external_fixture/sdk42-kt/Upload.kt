import aws.sdk.kotlin.services.s3.S3Client
import aws.sdk.kotlin.services.s3.model.PutObjectRequest
import com.google.firebase.messaging.FirebaseMessaging

suspend fun uploadAmbient(s3: S3Client) {
    s3.putObject(PutObjectRequest { bucket = "media"; key = "a.txt" })
}

suspend fun uploadExplicit(s3: S3Client) {
    val key = System.getenv("AWS_ACCESS_KEY_ID")
    val bucket = System.getenv("BUCKET")
    s3.putObject(PutObjectRequest { this.bucket = bucket; this.key = "b.txt" })
}

fun notifyShipped() {
    FirebaseMessaging.getInstance()
}
