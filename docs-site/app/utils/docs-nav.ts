export interface DocLink {
  slug: string
  title: string
  keywords?: string[]
}

export interface DocGroup {
  title: string
  items: DocLink[]
}

export interface DocSurroundLink {
  title: string
  path: string
  description?: string
}

/** Sidebar order and the short labels. Page H1s stay in `docs/`. */
export const docGroups: DocGroup[] = [
  {
    title: 'Get started',
    items: [
      { slug: 'quickstart', title: 'Quick start' },
      { slug: 'install', title: 'Install' },
      { slug: 'cloud-agents', title: 'Cloud agents' },
      { slug: 'viz', title: 'Visual view', keywords: ['serve', 'cg serve', 'graph view'] }
    ]
  },
  {
    title: 'Guides',
    items: [
      { slug: 'plans', title: 'Plans' },
      { slug: 'diff-impact', title: 'Review scope' },
      { slug: 'reuse', title: 'Reuse' },
      { slug: 'stale', title: 'Stale' },
      { slug: 'verify', title: 'Verify' },
      { slug: 'live-web-targets', title: 'Live web targets' },
      { slug: 'native-binaries', title: 'Native binaries' },
      { slug: 'ai-tools', title: 'AI tools' },
      { slug: 'channels-and-tests', title: 'Channels, tests' },
      { slug: 'surface', title: 'Attack surface' }
    ]
  },
  {
    title: 'Languages',
    items: [
      { slug: 'python', title: 'Python' },
      { slug: 'ts-frameworks', title: 'TS frameworks' },
      { slug: 'php', title: 'PHP' },
      { slug: 'go', title: 'Go' },
      { slug: 'csharp', title: 'C#' },
      { slug: 'kotlin', title: 'Kotlin' },
      { slug: 'java', title: 'Java' },
      { slug: 'swift', title: 'Swift' },
      { slug: 'objc', title: 'Objective-C' },
      { slug: 'native', title: 'Rust, C, C++' },
      { slug: 'platforms', title: 'Platforms' }
    ]
  },
  {
    title: 'Concepts',
    items: [
      { slug: 'architecture', title: 'Architecture' },
      { slug: 'completeness', title: 'Completeness' },
      { slug: 'parity', title: 'Parity' },
      { slug: 'value-facts', title: 'Value facts' },
      { slug: 'generated', title: 'Generated' },
      { slug: 'bridges', title: 'Bridges' },
      { slug: 'external', title: 'External' },
      { slug: 'protocols', title: 'Protocols' }
    ]
  },
  {
    title: 'Reference',
    items: [
      { slug: 'cli', title: 'CLI' },
      { slug: 'mcp', title: 'MCP' },
      { slug: 'mcp/sample_outputs', title: 'MCP samples' },
      { slug: 'configuration', title: 'Configuration' },
      { slug: 'schema', title: 'Schema' },
      { slug: 'limitations', title: 'Limitations' },
      { slug: 'validation', title: 'Validation' },
      { slug: 'validation-log', title: 'Validation log' }
    ]
  }
]

export const docPages = docGroups.flatMap(group =>
  group.items.map(item => ({
    ...item,
    group: group.title,
    path: `/docs/${item.slug}`
  }))
)

export const docRoutes = docPages.map(item => item.path)

const pagesByPath = new Map(docPages.map(item => [item.path, item]))
const pagesBySlug = new Map(docPages.map(item => [item.slug, item]))

export function docPath(slug: string): string {
  return `/docs/${slug}`
}

export function findDocByPath(path: string) {
  const clean = path.replace(/\/$/, '') || path
  return pagesByPath.get(clean)
}

export function findDocBySlug(slug: string) {
  return pagesBySlug.get(slug)
}

export function titleForDocPath(path: string): string | undefined {
  const base = path.split('#')[0] || path
  return findDocByPath(base)?.title
}

export function groupForDocPath(path: string): string | undefined {
  const base = path.split('#')[0] || path
  return findDocByPath(base)?.group
}

export function surroundForDocPath(path: string): Array<DocSurroundLink | null> {
  const clean = path.replace(/\/$/, '') || path
  const index = docPages.findIndex(item => item.path === clean)
  if (index === -1) {
    return [null, null]
  }
  const prev = index > 0 ? docPages[index - 1] : null
  const next = index < docPages.length - 1 ? docPages[index + 1] : null
  return [
    prev ? { title: prev.title, path: prev.path } : null,
    next ? { title: next.title, path: next.path } : null
  ]
}
