import { listDocsSourcePages, siteOrigin } from '../utils/docs-source'

export default defineEventHandler((event) => {
  const origin = siteOrigin()
  const pages = listDocsSourcePages()
  const chunks = [
    '# code-graph documentation',
    '',
    `Source: ${origin}/docs/quickstart`,
    ''
  ]

  for (const page of pages) {
    chunks.push(`<!-- ${origin}${page.path} -->`)
    chunks.push(page.markdown.trimEnd())
    chunks.push('')
  }

  setHeader(event, 'content-type', 'text/plain; charset=utf-8')
  return `${chunks.join('\n')}\n`
})
