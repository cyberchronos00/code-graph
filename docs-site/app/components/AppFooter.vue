<script setup lang="ts">
const config = useRuntimeConfig()
const version = config.public.version
const changelogUrl = config.public.changelogUrl
</script>

<template>
  <UFooter>
    <template #left>
      <p class="text-sm text-muted">
        code-graph docs
        <span v-if="version"> · v{{ version }}</span>
        ·
        <a
          :href="changelogUrl"
          target="_blank"
          rel="noreferrer"
          class="text-primary underline decoration-primary/40 underline-offset-3 hover:decoration-primary focus-visible:rounded-xs focus-visible:outline-3 focus-visible:outline-primary/25"
        >
          Changelog
        </a>
      </p>
    </template>
    <template #right>
      <UButton
        to="https://github.com/cyberchronos00/code-graph"
        target="_blank"
        color="neutral"
        variant="ghost"
        icon="i-simple-icons-github"
        aria-label="GitHub"
      />
    </template>
  </UFooter>
</template>
