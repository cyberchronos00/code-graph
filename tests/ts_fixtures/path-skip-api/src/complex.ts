import { Elysia } from 'elysia'

const need = '/alpha'

export const complexApp = new Elysia({ name: 'maybe-gate' })
  .onBeforeHandle(({ request, set }) => {
    const pathname = new URL(request.url).pathname
    if (pathname.startsWith(need) && request.headers.get('x-skip')) return
    set.status = 401
    return 'unauthorized'
  })
  .get('/alpha', () => 'a')
  .post('/beta', () => 'b')
