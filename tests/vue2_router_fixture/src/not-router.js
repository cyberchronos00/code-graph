class Router {
  constructor(opts) { this.opts = opts }
}

export const fake = new Router({
  routes: [
    { path: '/phantom', name: 'phantom', component: { template: '<p>no</p>' } },
  ],
})
