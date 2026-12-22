const cluster = require('cluster');
// cluster.fork with no isPrimary / isWorker split: messages stay unlinked
cluster.fork();
process.on('message', (msg) => console.log(msg));
