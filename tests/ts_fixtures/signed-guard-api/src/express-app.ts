import express from 'express'
import { ledgerValid } from './verify'

export const expressApp = express()

function ledgerGate(req: { headers: Record<string, string | undefined> }, res: { status: (n: number) => { end: (s?: string) => void } }, next: () => void) {
  const secret = process.env.LEDGER_SECRET
  if (!secret) {
    res.status(503).end('not configured')
    return
  }
  const sig = req.headers['x-ledger-signature']
  const ts = req.get('X-Ledger-Timestamp')
  if (!sig || !ts || !ledgerValid(secret, ts, sig, '')) {
    res.status(401).end('unauthorized')
    return
  }
  next()
}

expressApp.use(ledgerGate)
expressApp.post('/ex/charge', (_req, res) => { res.end('ok') })
