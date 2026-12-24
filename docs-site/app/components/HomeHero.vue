<script setup lang="ts">
const command = 'cg impact StockService::reserve'
const copied = ref(false)

async function copyCommand() {
  try {
    await navigator.clipboard.writeText(command)
    copied.value = true
    window.setTimeout(() => {
      copied.value = false
    }, 1600)
  }
  catch {
    copied.value = false
  }
}
</script>

<template>
  <section class="relative isolate min-h-[100svh] overflow-hidden">
    <HomeGraph class="absolute inset-0 z-0" />

    <div
      class="hero-scrim pointer-events-none absolute inset-0 z-[1]"
      aria-hidden="true"
    />
    <div
      class="pointer-events-none absolute inset-0 z-[1] bg-[radial-gradient(ellipse_48%_62%_at_8%_58%,var(--ui-bg)_0%,color-mix(in_oklab,var(--ui-bg)_70%,transparent)_38%,transparent_64%)]"
      aria-hidden="true"
    />
    <div
      class="pointer-events-none absolute inset-x-0 top-0 z-[1] h-24 bg-gradient-to-b from-[var(--ui-bg)] to-transparent"
      aria-hidden="true"
    />
    <div
      class="pointer-events-none absolute inset-x-0 bottom-0 z-[1] h-36 bg-gradient-to-b from-transparent to-[var(--ui-bg)]"
      aria-hidden="true"
    />
    <div
      class="hero-grid pointer-events-none absolute inset-0 z-[1]"
      aria-hidden="true"
    />
    <div
      class="hero-wash pointer-events-none absolute inset-0 z-[1]"
      aria-hidden="true"
    />

    <div class="relative z-10 mx-auto flex min-h-[100svh] max-w-6xl flex-col justify-center px-4 py-28 sm:px-6 lg:py-32">
      <div class="max-w-3xl">
        <p class="font-mono text-xs tracking-[0.22em] text-cg-lime-800 uppercase dark:text-cg-lime-300">
          cg · local graph
        </p>
        <h1 class="mt-6 max-w-4xl text-[clamp(3.4rem,8.4vw,6.75rem)] leading-[0.9] font-semibold tracking-[-0.045em] text-zinc-950 dark:text-white">
          See what a
          <span class="block">change <span class="text-cg-lime-800 dark:text-cg-lime-300">affects</span></span>
        </h1>
        <p class="mt-8 max-w-xl text-lg leading-relaxed text-zinc-700 sm:text-xl dark:text-zinc-300">
          See every route, function, table and config key a change affects, with the file and line for each step. Unlike text search, it follows calls across files, frameworks and linked repos, and your AI agent can ask it the same questions.
        </p>
        <p class="mt-6 flex flex-wrap items-center gap-2 font-mono text-sm text-zinc-800 sm:text-base dark:text-zinc-200">
          <span>
            <span class="text-cg-lime-800 dark:text-cg-lime-300">$</span>
            {{ command }}
          </span>
          <button
            type="button"
            class="rounded-md px-2 py-1 font-mono text-xs text-zinc-600 hover:bg-zinc-200/80 hover:text-zinc-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-cg-lime-700 dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-100 dark:focus-visible:outline-cg-lime-300"
            @click="copyCommand"
          >
            {{ copied ? 'Copied' : 'Copy' }}
          </button>
        </p>
        <p
          class="sr-only"
          role="status"
        >
          {{ copied ? 'Copied command' : '' }}
        </p>
        <div class="mt-10 flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-center">
          <UButton
            to="/docs/quickstart"
            color="primary"
            size="xl"
            icon="i-lucide-book-open"
            class="w-full justify-center shadow-[0_12px_40px_-14px_rgba(147,182,0,0.85)] sm:w-auto"
          >
            Quick start
          </UButton>
          <div class="grid grid-cols-2 gap-3 sm:contents">
            <UButton
              to="/docs/cli"
              color="neutral"
              variant="outline"
              size="xl"
              class="w-full justify-center sm:w-auto"
            >
              CLI reference
            </UButton>
            <UButton
              to="/docs/viz"
              color="neutral"
              variant="ghost"
              size="xl"
              icon="i-lucide-share-2"
              class="w-full justify-center sm:w-auto"
            >
              Visual view
            </UButton>
          </div>
        </div>
        <ul class="mt-10 flex flex-wrap gap-x-5 gap-y-1 text-xs text-zinc-600 dark:text-zinc-400">
          <li class="inline-flex items-center gap-1.5">
            <span class="size-1.5 rounded-full bg-cg-lime-700 dark:bg-cg-lime-400" />
            Calls
          </li>
          <li class="inline-flex items-center gap-1.5">
            <span class="size-1.5 rounded-full bg-cg-violet-700 dark:bg-cg-violet-300" />
            Data
          </li>
          <li class="inline-flex items-center gap-1.5">
            <span class="size-1.5 rounded-full bg-zinc-600 dark:bg-zinc-300" />
            Boundaries
          </li>
        </ul>
      </div>
    </div>
  </section>
</template>

<style scoped>
.hero-grid {
  background-image:
    linear-gradient(to right, color-mix(in oklab, var(--ui-border) 65%, transparent) 1px, transparent 1px),
    linear-gradient(to bottom, color-mix(in oklab, var(--ui-border) 65%, transparent) 1px, transparent 1px);
  background-size: 72px 72px;
  mask-image: radial-gradient(ellipse at 68% 42%, black 10%, transparent 70%);
}

.hero-scrim {
  background: linear-gradient(
    to right,
    var(--ui-bg) 0%,
    color-mix(in oklab, var(--ui-bg) 92%, transparent) 38%,
    color-mix(in oklab, var(--ui-bg) 55%, transparent) 52%,
    transparent 62%
  );
}

.dark .hero-scrim {
  background: linear-gradient(
    to right,
    color-mix(in oklab, var(--ui-bg) 55%, transparent) 0%,
    transparent 48%
  );
}
</style>
