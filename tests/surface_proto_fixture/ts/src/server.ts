import express from 'express'
import { dnsLookup, fetchUrl, ftpGet, ldapCertOff, ldapSearch, sendMail, snmpGet, sshLoose } from './clients'

const app = express()

app.delete('/admin/orders', async (_req, res) => {
  res.json({ purged: true })
})

app.post('/hooks/github-open', express.json(), (req, res) => {
  if (req.headers['x-github-event'] === 'issues') {
    res.sendStatus(202)
    return
  }
  res.sendStatus(200)
})

app.get('/ldap', async (req, res) => {
  await ldapSearch(req)
  res.json({ ok: true })
})

app.get('/ldap-cert', async (_req, res) => {
  await ldapCertOff()
  res.json({ ok: true })
})

app.get('/mail', async (_req, res) => {
  await sendMail()
  res.json({ ok: true })
})

app.get('/snmp', (_req, res) => {
  snmpGet()
  res.json({ ok: true })
})

app.get('/dns', (req, res) => {
  dnsLookup(String(req.query.host))
  res.json({ ok: true })
})

app.get('/fetch', async (req, res) => {
  await fetchUrl(String(req.query.url))
  res.json({ ok: true })
})

app.get('/ftp', async (_req, res) => {
  await ftpGet()
  res.json({ ok: true })
})

app.get('/ssh', (_req, res) => {
  sshLoose()
  res.json({ ok: true })
})

app.listen(3000)
