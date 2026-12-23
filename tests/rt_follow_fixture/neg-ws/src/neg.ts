import { WebSocketServer } from 'ws'

const wss = new WebSocketServer({ port: 9300, path: '/neg' })

export function onNeg(ws: { send: (s: string) => void; on: (e: string, h: (d: string) => void) => void }) {
  ws.on('message', (raw: string) => {
    const msg = JSON.parse(raw)
    if (msg.kindness === 'join') {
      ws.send(raw)
    }
    switch (msg.role) {
      case 'admin':
        break
    }
  })
}

wss.on('connection', onNeg)

export function plainEvents(es: EventSource) {
  es.addEventListener('message', () => {})
  es.onmessage = () => {}
}
