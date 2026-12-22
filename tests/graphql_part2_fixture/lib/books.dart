import 'package:graphql_flutter/graphql_flutter.dart';

const GET_BOOKS = r'''
  query FlutterBooks {
    books { id title }
  }
''';

Future<void> loadBooks(GraphQLClient client) async {
  final options = QueryOptions(document: gql(GET_BOOKS));
  await client.query(options);
}

Future<void> addBook(GraphQLClient client) async {
  final options = MutationOptions(document: gql(r'''
    mutation FlutterAddBook($title: String!) {
      addBook(title: $title) { id }
    }
  '''));
  await client.mutate(options);
}

Future<void> ferryBooks(Client client) async {
  await client.request(GGetBookReq());
}

class GraphQLClient {
  Future query(dynamic options) async {}
  Future mutate(dynamic options) async {}
}

class Client {
  Future request(dynamic req) async {}
}

class QueryOptions {
  QueryOptions({required dynamic document});
}
class MutationOptions {
  MutationOptions({required dynamic document});
}
class GGetBookReq {}

dynamic gql(dynamic x) => x;
