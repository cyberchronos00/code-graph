<script lang="ts">
  import BookCard from "$lib/components/BookCard.svelte";

  const books = [
    { id: "1", title: "Kindred" },
    { id: "2", title: "Dune" }
  ];
  fetch("/api/books/");
</script>

<h1>Books</h1>
{#each books as b}
  <BookCard book={b} />
  <a href="/books/{b.id}">{b.title}</a>
{/each}
