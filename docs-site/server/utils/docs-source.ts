import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { dirname, join, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { docPages } from '../../app/utils/docs-nav'

function resolveDocsDir(): string {
  const here = dirname(fileURLToPath(import.meta.url))
  const candidates = [
    resolve(process.cwd(), '../docs'),
    resolve(process.cwd(), 'docs'),
    resolve(here, '../../../docs'),
    resolve(here, '../../../../docs')
  ]
  const found = candidates.find(dir => existsSync(dir))
  if (!found) {
    throw new Error(`Could not find docs/ from ${process.cwd()}`)
  }
  return found
}

let docsDir: string | undefined

function docsRoot(): string {
  docsDir ||= resolveDocsDir()
  return docsDir
}

export interface DocsSourcePage {
  slug: string
  title: string
  path: string
  group: string
  file: string
  markdown: string
  description: string
}

function firstParagraph(markdown: string): string {
  const lines = markdown.split(/\r?\n/)
  const body: string[] = []
  let seenTitle = false
  for (const line of lines) {
    if (!seenTitle) {
      if (line.startsWith('# ')) {
        seenTitle = true
      }
      continue
    }
    if (!line.trim()) {
      if (body.length) {
        break
      }
      continue
    }
    if (line.startsWith('#')) {
      break
    }
    body.push(line.trim())
  }
  return body.join(' ').replace(/\s+/g, ' ').trim()
}

function walkMarkdown(dir: string, files: string[] = []): string[] {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name)
    if (entry.isDirectory()) {
      if (entry.name === 'media') {
        continue
      }
      walkMarkdown(full, files)
    }
    else if (entry.name.endsWith('.md')) {
      files.push(full)
    }
  }
  return files
}

export function listDocsSourcePages(): DocsSourcePage[] {
  const root = docsRoot()
  const files = walkMarkdown(root)
  const bySlug = new Map<string, string>()
  for (const file of files) {
    const slug = relative(root, file).replace(/\\/g, '/').replace(/\.md$/, '')
    bySlug.set(slug, file)
  }

  return docPages.map((page) => {
    const file = bySlug.get(page.slug)
    if (!file) {
      throw new Error(`Missing docs file for sidebar slug: ${page.slug}`)
    }
    const markdown = readFileSync(file, 'utf8')
    return {
      slug: page.slug,
      title: page.title,
      path: page.path,
      group: page.group,
      file,
      markdown,
      description: firstParagraph(markdown)
    }
  })
}

export function siteOrigin(): string {
  return 'https://code-graph.cyberchronos00.workers.dev'
}
