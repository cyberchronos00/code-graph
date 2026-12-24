import { listDocsSourcePages, siteOrigin } from '../utils/docs-source'

export default defineEventHandler((event) => {
  const origin = siteOrigin()
  const pages = listDocsSourcePages()
  const groups = new Map<string, typeof pages>()
  for (const page of pages) {
    const bucket = groups.get(page.group) || []
    bucket.push(page)
    groups.set(page.group, bucket)
  }

  const lines = [
    '# code-graph',
    '',
    '> Deterministic local code graph. See every route, function, table and config key a change affects, with the file and line for each step.',
    '',
    `Docs: ${origin}/docs/quickstart`,
    ''
  ]

  for (const [group, items] of groups) {
    lines.push(`## ${group}`, '')
    for (const page of items) {
      const summary = page.description ? `: ${page.description}` : ''
      lines.push(`- [${page.title}](${origin}${page.path})${summary}`)
    }
    lines.push('')
  }

  setHeader(event, 'content-type', 'text/plain; charset=utf-8')
  return lines.join('\n')
})
