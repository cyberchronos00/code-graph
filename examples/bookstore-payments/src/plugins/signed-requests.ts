import { createHmac, timingSafeEqual } from 'crypto'
import { Elysia } from 'elysia'

function valid(secret: string, request: Request, sig: string, ts: string): boolean {
  const want = createHmac('sha256', secret).update(`${request.method}.${ts}`).digest('hex')
  if (Math.abs(Date.now() - Number(ts)) > 300_000) return false
  try {
    return timingSafeEqual(Buffer.from(want), Buffer.from(sig))
  } catch {
    return false
  }
}

export const signedRequests = new Elysia({ name: 'signed-requests' })
  .onRequest(({ request, set }) => {
    const secret = process.env.PAYMENTS_SECRET
    if (!secret) { set.status = 503; return 'not configured' }
    const sig = request.headers.get('X-Book-Signature')
    const ts = request.headers.get('X-Book-Timestamp')
    if (!sig || !ts || !valid(secret, request, sig, ts)) { set.status = 401; return 'unauthorized' }
  })
  .as('scoped')
