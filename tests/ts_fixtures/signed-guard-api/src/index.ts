import { Elysia } from 'elysia'
import { ledgerValid } from './verify'
import { expressApp } from './express-app'

export const signedGate = new Elysia({ name: 'ledger-signed' })
  .onRequest(({ request, set }) => {
    const secret = process.env.LEDGER_SECRET
    if (!secret) { set.status = 503; return 'not configured' }
    const sig = request.headers.get('X-Ledger-Signature')
    const ts = request.headers.get('X-Ledger-Timestamp')
    if (!sig || !ts || !ledgerValid(secret, ts, sig, '')) { set.status = 401; return 'unauthorized' }
  })
  .as('scoped')

export const holdOnly = new Elysia({ name: 'hold-only' })
  .onRequest(({ set }) => {
    if (!process.env.LEDGER_READY) { set.status = 503; return 'hold' }
  })
  .as('scoped')

export const app = new Elysia()
  .use(signedGate)
  .post('/ledger/charge', () => ({ ok: true }))

export const holdApp = new Elysia({ prefix: '/hold' })
  .use(holdOnly)
  .get('/ping', () => ({ ok: true }))

export { expressApp }
