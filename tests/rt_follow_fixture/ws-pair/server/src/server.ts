import { WebSocketServer } from 'ws'
import http from 'http'

const wss = new WebSocketServer({ port: 9200, path: '/live' })

export function onLive(ws: { send: (s: string) => void; on: (e: string, h: (d: string) => void) => void }) {
  ws.on('message', (raw: string) => {
    const msg = JSON.parse(raw)
    switch (msg.type) {
      case 'join':
        ws.send(JSON.stringify({ type: 'joined' }))
        break
      case 'chat':
        ws.send(JSON.stringify({ type: 'chat' }))
        break
    }
  })
}

wss.on('connection', onLive)

export function events(req: http.IncomingMessage, res: http.ServerResponse) {
  res.writeHead(200, { 'Content-Type': 'text/event-stream' })
  res.write('event: tick\n')
  res.write('data: 1\n\n')
}

export function honoTicks(stream: { writeSSE: (m: { event: string; data: string }) => void }) {
  stream.writeSSE({ event: 'ready', data: '1' })
}

const app = require('express')()
app.get('/events', events)
app.get('/hono-events', honoTicks)
app.listen(9201)
