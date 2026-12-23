import http from 'http'
import { WebSocketServer } from 'ws'

const wss = new WebSocketServer({ noServer: true })

export function attach(server: http.Server) {
  const table = new Map<string, WebSocketServer>()
  table.set('/from-map', wss)
  server.on('upgrade', (req, socket, head) => {
    const pathname = new URL(req.url || '', 'http://x').pathname
    const target = table.get(pathname)
    target?.handleUpgrade(req, socket, head, (ws) => target.emit('connection', ws, req))
  })
}

export function onConn() {}
wss.on('connection', onConn)
