import { Hono } from 'hono'

export const honoApp = new Hono()

async function orderGate(c: { req: { path: string; header: (n: string) => string | undefined }; text: (b: string, s?: number) => unknown }, next: () => Promise<void>) {
  if (!c.req.path.startsWith('/ho/orders')) return next()
  if (!c.req.header('x-sign')) return c.text('unauthorized', 401)
  await next()
}

honoApp.use(orderGate)
honoApp.get('/ho/health', (c) => c.text('ok'))
honoApp.post('/ho/orders', (c) => c.text('created'))
