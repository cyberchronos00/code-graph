// process messages without cluster.fork: must not become a cluster endpoint
process.on('message', (msg) => {
  console.log(msg);
});
process.send({ type: 'nope' });
