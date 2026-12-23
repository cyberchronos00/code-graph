import Redis from 'ioredis'
import { loadEnv } from './dto'

export function fromDto() {
  const dto = loadEnv()
  return new Redis({ host: dto.REDIS_HOST, port: Number(dto.REDIS_PORT) })
}
