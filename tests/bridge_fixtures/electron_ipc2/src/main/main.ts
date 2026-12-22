import { BrowserWindow, MessageChannelMain, ipcMain, utilityProcess } from 'electron'
import * as path from 'path'

let win: BrowserWindow | null = null

export function createWindow() {
  win = new BrowserWindow({ webPreferences: { preload: 'preload.js' } })
  win.loadFile('index.html')
}

export function openPort() {
  const { port1, port2 } = new MessageChannelMain()
  port1.on('message', onMainPort)
  port1.postMessage('from-main')
  win?.webContents.postMessage('port-channel', null, [port2])
}

export function onMainPort() {
  return 'main-got-port'
}

export function replyPort() {
  const { port1, port2 } = new MessageChannelMain()
  ipcMain.on('port-from-renderer', (e) => {
    const [port] = e.ports
    port.on('message', onMainReply)
    port.postMessage('ack-from-main')
  })
  void port1
  void port2
}

export function onMainReply() {
  return 'main-got-reply'
}

export function registerWinIpc(w: BrowserWindow) {
  w.webContents.ipc.handle('win:read', async () => 'ok')
  w.webContents.ipc.handleOnce('win:once', async () => 'once')
  w.webContents.ipc.on('win:save', onWinSave)
  w.webContents.ipc.once('win:ping', onWinPing)
}

export function onWinSave() {
  return 'saved'
}

export function onWinPing() {
  return 'pong'
}

export function notifyTheme() {
  win?.webContents.send('theme:changed', 'dark')
}

export function notifyMapped() {
  win?.webContents.send('fiddle:run')
}

export function startUtility() {
  const child = utilityProcess.fork(path.join(__dirname, '../utility/utility-child.ts'))
  child.on('message', onUtility)
  child.postMessage('ping')
}

export function onUtility() {
  return 'pong'
}

export function unusedPort() {
  const { port1, port2 } = new MessageChannelMain()
  port1.postMessage('never-handed-over')
  void port2
}

export function dynamicPort(channel: string) {
  const { port1, port2 } = new MessageChannelMain()
  win?.webContents.postMessage(channel, null, [port2])
  void port1
}
