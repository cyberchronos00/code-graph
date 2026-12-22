<template>
  <NuxtLink :to="props.to">
    <slot />
  </NuxtLink>
</template>
<script setup lang="ts">
const props = defineProps<{ to: string }>()
</script>
