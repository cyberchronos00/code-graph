<script lang="ts">
  let { children } = $props();
</script>

<nav>
  <a href="/">Shop</a>
  <a href="/cart">Cart</a>
</nav>

{@render children()}
