export async function load({ fetch, params }) {
  const res = await fetch(`/api/books/${params.id}/`);
  return { book: await res.json() };
}
