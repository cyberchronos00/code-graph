import Router from 'vue-router'
import Archive from './views/Archive.vue'

export function makeLegacyRouter() {
  return new Router({
    routes: [
      { path: '/archive', name: 'archive', component: Archive },
    ],
  })
}
