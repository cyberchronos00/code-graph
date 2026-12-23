<script lang="ts">
  let { book } = $props();
</script>

<article>
  <h2>{book.title}</h2>
  <a href="/books/{book.id}">{book.title}</a>
</article>
