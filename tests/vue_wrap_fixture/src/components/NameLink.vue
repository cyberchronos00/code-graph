<template>
  <router-link :to="{ name: props.name }">
    <slot />
  </router-link>
</template>
<script setup lang="ts">
const props = defineProps<{ name: string }>()
</script>
