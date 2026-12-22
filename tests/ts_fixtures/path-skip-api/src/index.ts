import { Elysia } from 'elysia'
import { prefixApp } from './prefix'
import { skipEq, skipArr, skipRe, skipInc } from './skip'
import { complexApp } from './complex'
import { expressApp } from './express-app'
import { honoApp } from './hono-app'

export const app = new Elysia()
  .use(prefixApp)
  .use(skipEq)
  .use(skipArr)
  .use(skipRe)
  .use(skipInc)
  .use(complexApp)

export { expressApp, honoApp }
