import nodemailer from 'nodemailer'

export function transport(options: { host: string; port: number }) {
  return nodemailer.createTransport(options)
}

export function mailer() {
  return transport({ host: process.env.SMTP_HOST as string, port: Number(process.env.SMTP_PORT) })
}
