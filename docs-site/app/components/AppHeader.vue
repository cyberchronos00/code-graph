<script setup lang="ts">
const { header } = useAppConfig()
const version = useRuntimeConfig().public.version
</script>

<template>
  <UHeader :to="header?.to || '/'">
    <template #title>
      <span class="font-semibold tracking-tight text-highlighted">
        <span class="text-primary">cg</span>
        <span class="text-muted font-normal"> / </span>
        code-graph
      </span>
      <span
        v-if="version"
        class="ms-2 hidden rounded-full border border-default px-2 py-0.5 font-mono text-[11px] text-muted sm:inline"
      >
        v{{ version }}
      </span>
    </template>

    <UContentSearchButton
      v-if="header?.search"
      :collapsed="false"
      class="w-full max-w-sm"
    />

    <template #right>
      <UButton
        to="/docs/quickstart"
        color="neutral"
        variant="ghost"
        class="hidden sm:inline-flex"
      >
        Docs
      </UButton>

      <UContentSearchButton
        v-if="header?.search"
        class="lg:hidden"
      />

      <UColorModeButton v-if="header?.colorMode" />

      <UButton
        v-for="(link, index) of header?.links || []"
        :key="index"
        color="neutral"
        variant="ghost"
        v-bind="link"
      />
    </template>

    <template #body>
      <DocsSidebar />
    </template>
  </UHeader>
</template>
