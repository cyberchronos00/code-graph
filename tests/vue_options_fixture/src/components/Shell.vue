<template>
  <Badge v-if="editing" />
  <Badge v-else />
</template>

<script>
import Badge from './Badge.vue'

export default {
  components: { Badge },
  data() {
    return { editing: false }
  },
}
</script>
