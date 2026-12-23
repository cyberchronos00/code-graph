import axios from 'axios'
import dns from 'node:dns'
import { Client as FtpClient } from 'basic-ftp'
import { Client as LdapClient } from 'ldapts'
import nodemailer from 'nodemailer'
import snmp from 'net-snmp'
import { Client as SshClient } from 'ssh2'

export async function ldapSearch(req: { query: { uid: string } }) {
  const client = new LdapClient({ url: 'ldap://dir.shop-ts.example:389' })
  await client.bind('cn=admin,dc=example', 'SURFEXT-TS-LDAP-PW')
  const uid = req.query.uid
  await client.search('dc=example', { filter: `(uid=${uid})` })
  await client.unbind()
}

export async function ldapCertOff() {
  const client = new LdapClient({
    url: 'ldaps://dir.shop-ts-insecure.example:636',
    tlsOptions: { rejectUnauthorized: false },
  })
  await client.bind('cn=admin,dc=example', process.env.LDAP_BIND_PASSWORD as string)
}

export async function sendMail() {
  const transport = nodemailer.createTransport({
    host: 'smtp.shop-ts.example',
    port: 25,
    secure: false,
    ignoreTLS: true,
    tls: { rejectUnauthorized: false },
    auth: { user: 'shop', pass: 'SURFEXT-TS-SMTP-PW' },
  })
  await transport.sendMail({ from: 'a@shop.example', to: 'b@shop.example', subject: 'hi', text: 'hi' })
}

export function snmpGet() {
  const session = snmp.createSession('snmp.shop-ts.example', 'SURFEXT-TS-SNMP-COMM')
  session.get(['1.3.6.1.2.1.1.1.0'], () => undefined)
}

export function dnsLookup(host: string) {
  dns.lookup(host, () => undefined)
}

export async function fetchUrl(url: string) {
  await axios.get(url)
}

export async function ftpGet() {
  const client = new FtpClient()
  await client.access({ host: 'ftp.shop-ts.example', user: 'shop', password: 'SURFEXT-TS-FTP-PW', secure: false })
}

export function sshLoose() {
  const client = new SshClient()
  client.connect({
    host: 'ssh.shop-ts.example',
    username: 'root',
    password: 'SURFEXT-TS-SSH-PW',
    hostVerifier: () => true,
  })
}
