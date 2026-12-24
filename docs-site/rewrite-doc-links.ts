const REPO = 'https://github.com/cyberchronos00/code-graph'

function splitHash(target: string): { path: string, hash: string } {
  const hashAt = target.indexOf('#')
  if (hashAt === -1) {
    return { path: target, hash: '' }
  }
  return { path: target.slice(0, hashAt), hash: target.slice(hashAt) }
}

/** Nuxt Content slugifies headings with a single hyphen; GitHub keeps `--`. */
export function collapseSiteHash(hash: string): string {
  if (!hash) {
    return ''
  }
  const raw = hash.startsWith('#') ? hash.slice(1) : hash
  return `#${raw.replace(/--+/g, '-')}`
}

function rewriteTarget(target: string): string | null {
  if (
    target.startsWith('http://')
    || target.startsWith('https://')
    || target.startsWith('mailto:')
  ) {
    return null
  }

  if (target.startsWith('#')) {
    const next = collapseSiteHash(target)
    return next === target ? null : next
  }

  if (target.startsWith('/')) {
    const { path, hash } = splitHash(target)
    if (!hash) {
      return null
    }
    const next = `${path}${collapseSiteHash(hash)}`
    return next === target ? null : next
  }

  const { path, hash } = splitHash(target)
  if (path.startsWith('../')) {
    const rel = path.replace(/^(\.\.\/)+/, '')
    return `${REPO}/blob/main/${rel}${hash}`
  }

  const cleaned = path.replace(/^\.\//, '')
  if (cleaned.endsWith('.md')) {
    const slug = cleaned.slice(0, -3)
    return `/docs/${slug}${collapseSiteHash(hash)}`
  }

  if (/\.(png|gif|jpe?g|svg|webp|mp4|webm)$/i.test(cleaned)) {
    const file = cleaned.replace(/^(?:docs\/)?media\//, '')
    return `/media/${file}${hash}`
  }

  return null
}

/** Point repo-relative doc links at this site; collapse GitHub `--` hashes on site URLs. */
export function rewriteDocLinks(body: string): string {
  return body.replace(/\]\((<)?([^)\s>]+)(>)?\)/g, (full, _open, target: string) => {
    const next = rewriteTarget(target)
    if (!next) {
      return full
    }
    return `](${next})`
  })
}
