import { Elysia } from 'elysia'

function signed({ request, set }: { request: Request; set: { status: number } }) {
  const pathname = new URL(request.url).pathname
  if (!pathname.startsWith('/orders')) return
  if (!request.headers.get('x-sign')) {
    set.status = 401
    return 'unauthorized'
  }
}

export const prefixApp = new Elysia({ name: 'signed' })
  .onRequest(signed)
  .get('/health', () => 'ok')
  .post('/orders', () => 'created')
  .get('/orders/:id', () => 'one')
