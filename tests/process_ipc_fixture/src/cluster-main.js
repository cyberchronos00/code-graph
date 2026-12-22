const cluster = require('cluster');

if (cluster.isPrimary) {
  const worker = cluster.fork();
  worker.send({ type: 'ping' });
  worker.on('message', (msg) => onWorker(msg));
  cluster.workers[worker.id].send({ type: 'again' });
  cluster.on('message', (w, msg) => onCluster(msg));
} else {
  process.on('message', (msg) => onPrimary(msg));
  process.send({ type: 'pong' });
}

function onWorker(msg) {
  console.log(msg);
}

function onCluster(msg) {
  console.log(msg);
}

function onPrimary(msg) {
  console.log(msg);
}
