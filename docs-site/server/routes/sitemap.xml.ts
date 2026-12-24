import { listDocsSourcePages, siteOrigin } from '../utils/docs-source'

function xmlEscape(value: string): string {
  return value
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
}

export default defineEventHandler((event) => {
  const origin = siteOrigin()
  const urls = ['/', ...listDocsSourcePages().map(page => page.path)]
  const body = [
    '<?xml version="1.0" encoding="UTF-8"?>',
    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ...urls.map(path => `  <url><loc>${xmlEscape(`${origin}${path === '/' ? '/' : path}`)}</loc></url>`),
    '</urlset>',
    ''
  ].join('\n')

  setHeader(event, 'content-type', 'application/xml; charset=utf-8')
  return body
})
