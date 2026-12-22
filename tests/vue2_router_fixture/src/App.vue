<template>
  <div>
    <router-link to="/">home</router-link>
    <router-link :to="{ name: 'reports-daily' }">daily</router-link>
    <router-link to="/archive">archive</router-link>
    <button @click="openEntry">entry</button>
    <button @click="goHome">back</button>
  </div>
</template>
<script>
export default {
  methods: {
    openEntry() {
      this.$router.push({ name: 'entry' })
    },
    goHome() {
      this.$router.replace('/')
    },
  },
}
</script>
