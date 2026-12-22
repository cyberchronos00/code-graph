export function boot() {
  process.parentPort.on('message', onParent)
  process.parentPort.postMessage('pong')
}

export function onParent() {
  return 'child-got'
}

boot()
