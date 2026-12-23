import { Client } from 'ssh2'
import SftpClient from 'ssh2-sftp-client'
import * as ftp from 'basic-ftp'
import RFB from '@novnc/novnc/lib/rfb'

export function sshExec() {
  const c = new Client()
  c.connect({ host: 'jump.example.net', username: 'ops', password: process.env.SSH_PASSWORD })
  c.exec('uname -a', () => {})
}

export function sshHostKeyOff() {
  const c = new Client()
  c.connect({
    host: 'loose.example.net',
    username: 'ops',
    password: 'fixture-ts-literal-pw',
    hostVerifier: () => true,
  })
}

export async function sftpUpload() {
  const sftp = new SftpClient()
  await sftp.connect({ host: 'files.example.net', port: 22, username: 'drop' })
  await sftp.put('local.bin', '/incoming/local.bin')
}

export async function ftpPut() {
  const client = new ftp.Client()
  await client.access({ host: 'ftp.example.net', user: 'anon', password: process.env.FTP_PASSWORD })
  await client.uploadFrom('a.bin', 'inbox/a.bin')
}

export function openVnc(el: HTMLElement) {
  return new RFB(el, 'ws://vnc.example.net:6080')
}
