import Home from './views/Home.vue'

export const routes = [
  { path: '/', name: 'home', component: Home },
  { path: '/entries/:id', name: 'entry', component: () => import('./views/Entry.vue') },
  {
    path: '/reports',
    component: () => import('./views/Reports.vue'),
    children: [
      { path: '', name: 'reports-home', component: () => import('./views/ReportsHome.vue') },
      { path: 'daily', name: 'reports-daily', components: { default: () => import('./views/Daily.vue') } },
    ],
  },
]
