<script lang="ts">
  import { cartCount } from "$lib/cart.svelte";
</script>

<h1>Cart ({cartCount()})</h1>
<form method="POST" action="?/checkout" use:enhance>
  <button type="submit">Checkout</button>
</form>
