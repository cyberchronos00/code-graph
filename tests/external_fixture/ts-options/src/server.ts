import express from 'express'
import { cache } from './cache'
import { fromDto } from './from-dto'
import { mailer } from './mail'

const app = express()
app.get('/health', (_req, res) => {
  cache()
  fromDto()
  mailer()
  res.json({ ok: true })
})
