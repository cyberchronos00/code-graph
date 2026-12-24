import { docPages, titleForDocPath } from './docs-nav'

/**
 * Nuxt Content FTS uses the unicode61 tokenizer: "_" and "-" are separators,
 * and terms are AND-ed. "MATCHES_ROUTE" is stored as MATCHES + ROUTE.
 */
export function toDocsSearchQuery(raw: string): string {
  const terms = raw
    .split(/[\s_-]+/)
    .map(term => term.trim())
    .filter(term => term.length > 0)
  return [...new Set(terms)].join(' ')
}

export interface DocsSearchHit {
  id: string
  title: string
  titles: string[]
  content: string
  level: number
  snippets?: {
    title?: string
    content?: string
  }
}

function pagePath(id: string): string {
  return id.split('#')[0] || id
}

/** Replace long H1 breadcrumbs with the concise sidebar title. */
export function remapDocsSearchHit(hit: DocsSearchHit): DocsSearchHit {
  const path = pagePath(hit.id)
  const navTitle = titleForDocPath(path)
  if (!navTitle) {
    return hit
  }
  const isPage = Number(hit.level) <= 1 || hit.id === path
  const title = isPage ? navTitle : hit.title
  return {
    ...hit,
    title,
    titles: [navTitle],
    snippets: hit.snippets
      ? {
          ...hit.snippets,
          title: isPage ? title : (hit.snippets.title || hit.title)
        }
      : hit.snippets
  }
}

function keywordBoost(query: string, hit: DocsSearchHit): number {
  const path = pagePath(hit.id)
  const page = docPages.find(item => item.path === path)
  if (!page) {
    return 0
  }
  const haystack = [page.title, page.slug, ...(page.keywords || [])].join(' ').toLowerCase()
  const terms = query.toLowerCase().split(/\s+/).filter(Boolean)
  return terms.reduce((score, term) => score + (haystack.includes(term) ? 1 : 0), 0)
}

export function rankDocsSearchHits(query: string, hits: DocsSearchHit[]): DocsSearchHit[] {
  const remapped = hits.map(remapDocsSearchHit)
  const scored = remapped.map((hit, index) => ({
    hit,
    index,
    boost: keywordBoost(query, hit)
  }))
  scored.sort((a, b) => b.boost - a.boost || a.index - b.index)

  const serve = /\bserve\b/i.test(query)
  if (!serve) {
    return scored.map(item => item.hit)
  }

  const vizHits = scored.filter(item => pagePath(item.hit.id) === '/docs/viz').map(item => item.hit)
  const rest = scored.filter(item => pagePath(item.hit.id) !== '/docs/viz').map(item => item.hit)
  if (vizHits.length === 0) {
    vizHits.push({
      id: '/docs/viz',
      title: 'Visual view',
      titles: ['Visual view'],
      content: 'Open the graph with cg serve.',
      level: 1
    })
  }
  return [...vizHits, ...rest]
}
