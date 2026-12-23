export function getEnv() {
  return {
    redis: { host: process.env.REDIS_HOST, port: Number(process.env.REDIS_PORT) },
  }
}
