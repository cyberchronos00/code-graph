import { contextBridge, ipcRenderer } from 'electron'

type Events = { 'theme:changed': string; 'fiddle:run': void }

const table = { 'run-fiddle': 'fiddle:run', 'theme-changed': 'theme:changed' } as const

export function on(channel: keyof Events, cb: (...a: any[]) => void) {
  ipcRenderer.on(channel, (_e, ...args) => cb(...args))
}

export function addEventListener(type: keyof typeof table, listener: (...a: any[]) => void) {
  const channel = table[type]
  ipcRenderer.on(channel, (_e, ...args) => listener(...args))
}

contextBridge.exposeInMainWorld('api', {
  on,
  addEventListener,
  read: () => ipcRenderer.invoke('win:read'),
  save: (v: string) => ipcRenderer.send('win:save', v),
})

ipcRenderer.on('port-channel', (e) => {
  const [port] = e.ports
  port.onmessage = onPreloadPort
  port.postMessage('from-preload')
})

export function onPreloadPort() {
  return 'preload-got-port'
}

export function handPortToMain() {
  const { port1, port2 } = new MessageChannel()
  port1.on('message', onPreloadReply)
  port1.postMessage('from-preload-reply')
  ipcRenderer.postMessage('port-from-renderer', null, [port2])
}

export function onPreloadReply() {
  return 'preload-got-reply'
}
