<script setup lang="ts">
import { docGroups, groupForDocPath } from '~/utils/docs-nav'

const STORAGE_KEY = 'cg-docs-nav-open'

const route = useRoute()
const currentPath = computed(() => route.path.replace(/\/$/, '') || '/')

function defaultOpen(): string[] {
  const active = groupForDocPath(currentPath.value)
  const next = new Set<string>(['Get started'])
  if (active) {
    next.add(active)
  }
  return [...next]
}

const openGroups = ref<string[]>(defaultOpen())

function persist(groups: string[]) {
  if (!import.meta.client) {
    return
  }
  localStorage.setItem(STORAGE_KEY, JSON.stringify(groups))
}

function readStored(): string[] | null {
  if (!import.meta.client) {
    return null
  }
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) {
      return null
    }
    const parsed = JSON.parse(raw)
    return Array.isArray(parsed) ? parsed.filter(item => typeof item === 'string') : null
  }
  catch {
    return null
  }
}

function isOpen(title: string) {
  return openGroups.value.includes(title)
}

function toggle(title: string) {
  if (isOpen(title)) {
    openGroups.value = openGroups.value.filter(item => item !== title)
  }
  else {
    openGroups.value = [...openGroups.value, title]
  }
  persist(openGroups.value)
}

function ensureActiveOpen() {
  const needed = defaultOpen()
  const merged = new Set([...openGroups.value, ...needed])
  openGroups.value = [...merged]
}

onMounted(() => {
  openGroups.value = readStored() || defaultOpen()
  ensureActiveOpen()
})

watch(currentPath, () => {
  if (!openGroups.value.length) {
    openGroups.value = defaultOpen()
  }
  ensureActiveOpen()
})
</script>

<template>
  <nav
    class="docs-sidebar"
    aria-label="Docs"
  >
    <div
      v-for="group in docGroups"
      :key="group.title"
      class="docs-sidebar-group"
    >
      <button
        type="button"
        class="docs-sidebar-toggle"
        :aria-expanded="isOpen(group.title)"
        @click="toggle(group.title)"
      >
        <span>{{ group.title }}</span>
        <UIcon
          name="i-lucide-chevron-down"
          class="docs-sidebar-chevron"
          :class="{ 'docs-sidebar-chevron-open': isOpen(group.title) }"
        />
      </button>
      <ul
        v-show="isOpen(group.title)"
        class="docs-sidebar-list"
      >
        <li
          v-for="item in group.items"
          :key="item.slug"
        >
          <NuxtLink
            :to="`/docs/${item.slug}`"
            class="docs-sidebar-link"
            :class="{ 'docs-sidebar-link-active': currentPath === `/docs/${item.slug}` }"
            :aria-current="currentPath === `/docs/${item.slug}` ? 'page' : undefined"
          >
            {{ item.title }}
          </NuxtLink>
        </li>
      </ul>
    </div>
  </nav>
</template>
