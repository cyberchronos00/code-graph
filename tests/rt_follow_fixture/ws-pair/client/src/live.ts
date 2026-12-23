export function connectLive() {
  const ws = new WebSocket('ws://127.0.0.1:9200/live')
  ws.onmessage = (ev) => {
    const data = JSON.parse(ev.data)
    if (data.type === 'joined') {
      console.log('in')
    }
  }
  ws.send(JSON.stringify({ type: 'join' }))
}

export function listenTicks() {
  const es = new EventSource('/events')
  es.addEventListener('tick', (ev) => {
    console.log(ev)
  })
}

export async function hub() {
  const connection = await new HubConnectionBuilder().withUrl('/chatHub').build()
  connection.on('Receive', (msg: string) => { console.log(msg) })
  await connection.invoke('Send', 'hi')
}

export function room() {
  const socket = new Socket('/socket')
  const ch = socket.channel('room:lobby')
  ch.on('new_msg', (p: unknown) => { console.log(p) })
  ch.push('new_msg', { body: 'hi' })
}

export function cable() {
  const consumer = createConsumer()
  consumer.subscriptions.create({ channel: 'ChatChannel' }, {
    received(data: { type?: string }) { console.log(data) },
  })
}

export async function webrtc() {
  const pc = new RTCPeerConnection()
  const ws = new WebSocket('ws://127.0.0.1:9200/live')
  pc.onicecandidate = (ev) => {
    ws.send(JSON.stringify({ type: 'ice', candidate: ev.candidate }))
  }
  const connection = await new HubConnectionBuilder().withUrl('/chatHub').build()
  pc.onicecandidate = (ev) => {
    connection.invoke('ice', ev.candidate)
  }
}

declare class HubConnectionBuilder { withUrl(u: string): { build(): Promise<{ on(e: string, h: unknown): void; invoke(e: string, m: string): Promise<void> }> } }
declare function createConsumer(): { subscriptions: { create(c: unknown, h: unknown): void } }
declare class Socket { constructor(u: string); channel(n: string): { on(e: string, h: unknown): void; push(e: string, p: unknown): void } }
declare class RTCPeerConnection { onicecandidate: ((ev: { candidate: unknown }) => void) | null }
