import { Elysia } from 'elysia'

const OPEN = ['/live', '/ready']
const PROBE = /^\/probe/

function deny({ set }: { set: { status: number } }) {
  set.status = 401
  return 'unauthorized'
}

export const skipEq = new Elysia()
  .onBeforeHandle(({ request, set }) => {
    const pathname = new URL(request.url).pathname
    if (pathname === '/ping') return
    return deny({ set })
  })
  .get('/ping', () => 'pong')
  .get('/status', () => 'up')

export const skipArr = new Elysia()
  .onBeforeHandle(({ request, set }) => {
    const pathname = new URL(request.url).pathname
    if (OPEN.includes(pathname)) return
    return deny({ set })
  })
  .get('/live', () => 'live')
  .get('/ready', () => 'ready')
  .post('/pay', () => 'paid')

export const skipRe = new Elysia()
  .onBeforeHandle(({ request, set }) => {
    const pathname = new URL(request.url).pathname
    if (PROBE.test(pathname)) return
    return deny({ set })
  })
  .get('/probe', () => 'probe')
  .post('/charge', () => 'charged')

export const skipInc = new Elysia()
  .onBeforeHandle(({ request, set }) => {
    if (request.url.includes('/pub/')) return
    return deny({ set })
  })
  .get('/pub/info', () => 'info')
  .post('/internal/run', () => 'ran')
