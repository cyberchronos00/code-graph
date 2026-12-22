<template>
  <section :data-name="name">{{ name }}</section>
</template>
<script setup lang="ts">
defineProps<{ name: string }>()
</script>
