<script lang="ts">
  import { goto } from "$app/navigation";

  let { data } = $props();

  function addToCart() {
    goto("/cart");
  }
</script>

<h1>{data.book.title}</h1>
<button onclick={addToCart}>Add to cart</button>
