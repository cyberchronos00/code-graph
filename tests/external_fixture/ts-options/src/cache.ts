import Redis from 'ioredis'
import { getEnv } from './env'

export function cache() {
  const { redis } = getEnv()
  return new Redis(redis)
}
