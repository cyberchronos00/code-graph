import Foundation

class BooksClient {
    let apollo: ApolloClient
    init(apollo: ApolloClient) { self.apollo = apollo }

    func load(id: String) {
        apollo.fetch(query: GetBookQuery(id: id))
    }

    func save(title: String) {
        apollo.perform(mutation: AddBookMutation(title: title))
    }
}

class ApolloClient {
    func fetch(query: Any) {}
    func perform(mutation: Any) {}
}

struct GetBookQuery { var id: String }
struct AddBookMutation { var title: String }
