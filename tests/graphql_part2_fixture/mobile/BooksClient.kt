package mobile

class BooksClient(private val apolloClient: ApolloClient) {
    suspend fun load(id: String) {
        apolloClient.query(GetBookQuery(id = id)).execute()
    }

    suspend fun save(title: String) {
        apolloClient.mutation(AddBookMutation(title = title)).execute()
    }
}

class ApolloClient {
    fun query(q: Any) = this
    fun mutation(m: Any) = this
    suspend fun execute() {}
}

class GetBookQuery(id: String)
class AddBookMutation(title: String)
