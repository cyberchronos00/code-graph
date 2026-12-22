declare global {
  interface Window { api: any }
}

const api = window.api

export function listenTheme() {
  window.api.on('theme:changed', onTheme)
}

export function onTheme() {
  return 'theme'
}

export function listenMapped() {
  api.addEventListener('run-fiddle', onRun)
}

export function onRun() {
  return 'run'
}

export function listenDynamic(name: string) {
  window.api.on(name, onTheme)
}

export function notAListener(x: any) {
  x.on('theme:changed', onTheme)
}

export function readWin() {
  return window.api.read()
}

export function saveWin(v: string) {
  window.api.save(v)
}
