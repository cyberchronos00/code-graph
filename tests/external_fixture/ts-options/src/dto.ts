import { plainToInstance } from 'class-transformer'
import { validateSync, IsString } from 'class-validator'

export class EnvDto {
  @IsString() REDIS_HOST!: string
  @IsString() REDIS_PORT!: string
}

export function loadEnv() {
  const config = process.env
  const dto = plainToInstance(EnvDto, config)
  validateSync(dto)
  return dto
}
