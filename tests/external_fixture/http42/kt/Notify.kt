import io.ktor.client.HttpClient
import io.ktor.client.request.get

suspend fun pingStripe(client: HttpClient) = client.get("https://api.stripe.com/v1/charges")

suspend fun pingPlain(client: HttpClient) = client.get("http://legacy.example/status")
