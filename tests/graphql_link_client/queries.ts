import { gql, useQuery } from '@apollo/client';

// schema copy so nested selections map books -> Book

export const GET_BOOKS = gql`
  query GetBooks {
    books { id title }
  }
`;

export function BooksPage() {
  const { data } = useQuery(GET_BOOKS);
  return data;
}
