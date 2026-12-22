import { createHmac, timingSafeEqual } from 'crypto'

export function ledgerValid(secret: string, stamp: string, sig: string, body: string): boolean {
  const want = createHmac('sha256', secret).update(`${stamp}.${body}`).digest('hex')
  const age = Math.abs(Date.now() - Number(stamp))
  if (age > 300_000) return false
  try {
    return timingSafeEqual(Buffer.from(want), Buffer.from(sig))
  } catch {
    return false
  }
}
