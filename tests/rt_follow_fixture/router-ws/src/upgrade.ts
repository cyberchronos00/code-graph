import http from 'http'
import { WebSocketServer } from 'ws'

const wss = new WebSocketServer({ noServer: true })
const router = { get(_p: string, _h: unknown) {} }

export function attach(server: http.Server) {
  router.get('/from-router', (req: http.IncomingMessage, socket: unknown, head: Buffer) => {
    wss.handleUpgrade(req, socket, head, (ws) => wss.emit('connection', ws, req))
  })
}

export function onConn() {}
wss.on('connection', onConn)
