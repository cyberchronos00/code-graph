import nodemailer from 'nodemailer'
import { ImapFlow } from 'imapflow'
import Imap from 'imap'

export const starttls = nodemailer.createTransport({
  host: 'smtp.ts.example',
  port: 587,
  secure: false,
  requireTLS: true,
  auth: { user: 'shop', pass: process.env.SMTP_PASSWORD },
})

export const implicit = nodemailer.createTransport({
  host: 'smtps.ts.example',
  port: 465,
  secure: true,
  auth: { user: 'shop', pass: process.env.SMTP_PASSWORD },
})

export const insecure = nodemailer.createTransport({
  host: 'smtp.insecure.example',
  port: 25,
  secure: false,
  ignoreTLS: true,
  tls: { rejectUnauthorized: false },
  auth: { user: 'shop', pass: 'fixture-ts-literal-pw' },
})

export async function sendWelcome() {
  await starttls.sendMail({ from: 'a@ts.example', to: 'b@ts.example', subject: 'hi', text: 'hi' })
}

export async function fetchInbox() {
  const client = new ImapFlow({
    host: 'imap.ts.example',
    port: 993,
    secure: true,
    auth: { user: 'shop', pass: process.env.IMAP_PASSWORD },
  })
  await client.connect()
  await client.mailboxOpen('INBOX')
  await client.idle()
}

export function legacyImap() {
  return new Imap({
    user: 'shop',
    password: process.env.IMAP_PASSWORD,
    host: 'imap.legacy.example',
    port: 143,
    tls: false,
  })
}
