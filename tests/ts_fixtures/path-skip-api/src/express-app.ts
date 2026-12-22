import express from 'express'

export const expressApp = express()

function orderGate(req: { path: string }, res: { status: (n: number) => { end: () => void } }, next: () => void) {
  if (!req.path.startsWith('/ex/orders')) return next()
  if (!(req as { headers?: { 'x-sign'?: string } }).headers?.['x-sign']) {
    res.status(401).end()
    return
  }
  next()
}

expressApp.use(orderGate)
expressApp.get('/ex/health', (_req, res) => { res.end('ok') })
expressApp.post('/ex/orders', (_req, res) => { res.end('created') })
