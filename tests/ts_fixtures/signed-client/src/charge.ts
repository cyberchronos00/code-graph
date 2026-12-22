import axios from 'axios'
import { createHmac } from 'crypto'

function ledgerHeaders(body: string): Record<string, string> {
  const stamp = String(Date.now())
  const sig = createHmac('sha256', process.env.LEDGER_SECRET || '').update(`${stamp}.${body}`).digest('hex')
  return { 'X-Ledger-Signature': sig, 'X-Ledger-Timestamp': stamp }
}

export async function chargeFetch(body: string) {
  const stamp = String(Date.now())
  const sig = createHmac('sha256', process.env.LEDGER_SECRET || '').update(`${stamp}.${body}`).digest('hex')
  return fetch(`${process.env.LEDGER_API_URL}/ledger/charge`, {
    method: 'POST',
    headers: { 'X-Ledger-Signature': sig, 'X-Ledger-Timestamp': stamp },
    body,
  })
}

export async function chargeAxios(body: string) {
  return axios.post(`${process.env.LEDGER_API_URL}/ledger/charge`, body, { headers: ledgerHeaders(body) })
}

export async function chargeBare(body: string) {
  return fetch(`${process.env.LEDGER_API_URL}/ledger/charge`, { method: 'POST', body })
}
