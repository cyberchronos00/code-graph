import { createRouter, createWebHistory } from 'vue-router'

export const routes = [
  { path: '/', name: 'inbox', component: () => import('./views/Inbox.vue') },
  { path: '/archive', name: 'archive', component: () => import('./views/Archive.vue') },
  { path: '/settings', name: 'settings', component: () => import('./views/Settings.vue') },
  { path: '/notes/:id', name: 'note', component: () => import('./views/Note.vue') },
]

export const router = createRouter({
  history: createWebHistory(),
  routes,
})

export function routerPush(name: string, params?: Record<string, string>) {
  return params === undefined
    ? router.push({ name })
    : router.push({ name, params })
}

export function goTo(routeName: string) {
  return router.replace({ name: routeName })
}

export function openPath(path: string) {
  return router.push(path)
}

export function logName(name: string) {
  return name
}
