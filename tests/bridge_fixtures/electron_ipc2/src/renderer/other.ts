// a MessageChannel that never crosses Electron IPC must not create an electron-port endpoint
export function localOnly() {
  const { port1, port2 } = new MessageChannel()
  port1.on('message', () => 1)
  port2.postMessage('local')
}
