<template>
  <RouterLink :aria-label="props.name" :to="props">
    <slot />
  </RouterLink>
</template>
<script setup lang="ts">
export interface BoardLinkProps {
  name: string
  params?: Record<string, string>
}
const props = withDefaults(defineProps<BoardLinkProps>(), {
  params: () => ({}),
})
</script>
