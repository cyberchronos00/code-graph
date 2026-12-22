export const resolvers = {
  Query: {
    books: () => [{ id: '1', title: 'A' }],
  },
  Book: {
    title: (book: { title: string }) => book.title,
  },
};
