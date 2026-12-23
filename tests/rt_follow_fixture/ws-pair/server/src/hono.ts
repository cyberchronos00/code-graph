export function ticks(stream: { writeSSE: (m: { event: string; data: string }) => void }) {
  stream.writeSSE({ event: 'tick', data: '1' })
}
