import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import cgDark from './shiki/cg-dark.json'
import cgLight from './shiki/cg-light.json'
import { rewriteDocLinks } from './rewrite-doc-links'
import { docRoutes } from './app/utils/docs-nav'

const rootDir = dirname(fileURLToPath(import.meta.url))

function readPackageVersion(): string {
  const source = readFileSync(resolve(rootDir, '../cg_code_graph/__init__.py'), 'utf8')
  return source.match(/__version__\s*=\s*"([^"]+)"/)?.[1] || '0.0.0'
}

export default defineNuxtConfig({
  modules: ['@nuxt/ui', '@nuxt/content', '@tresjs/nuxt'],

  runtimeConfig: {
    public: {
      siteUrl: 'https://code-graph.cyberchronos00.workers.dev',
      version: readPackageVersion(),
      changelogUrl: 'https://github.com/cyberchronos00/code-graph/blob/main/CHANGELOG.md'
    }
  },

  tres: {
    devtools: false
  },

  css: ['~/assets/css/main.css'],

  colorMode: {
    preference: 'system',
    fallback: 'light',
    classSuffix: ''
  },

  fonts: {
    families: [
      { name: 'Geist', provider: 'google', weights: [400, 500, 600, 700] },
      { name: 'Geist Mono', provider: 'google', weights: [400, 500, 600] },
      { name: 'Noto Sans JP', provider: 'google', weights: [400, 500, 700] }
    ]
  },

  icon: {
    serverBundle: 'local',
    clientBundle: {
      scan: true
    }
  },

  // Local `app/components/content/Tabs.vue` replaces Nuxt UI's prose tabs.
  mdc: {
    components: {
      map: {
        tabs: 'Tabs',
        'tabs-item': 'TabsItem'
      }
    }
  },

  content: {
    experimental: {
      sqliteConnector: 'native'
    },
    build: {
      markdown: {
        toc: {
          searchDepth: 4
        },
        highlight: {
          theme: {
            default: cgLight,
            light: cgLight,
            dark: cgDark
          },
          langs: [
            'python',
            'sql',
            'json',
            'yaml',
            'console',
            'shell',
            'bash',
            'toml',
            'typescript',
            'go',
            'csharp',
            'php',
            // Shiki has no `text` grammar; register a plain alias for ```text fences.
            { name: 'text', scopeName: 'text.plain', patterns: [] }
          ]
        }
      }
    }
  },

  routeRules: {
    '/docs': { redirect: '/docs/quickstart' }
  },

  nitro: {
    preset: 'cloudflare_module',
    cloudflare: {
      deployConfig: true,
      nodeCompat: true
    },
    prerender: {
      crawlLinks: true,
      routes: ['/', '/llms.txt', '/llms-full.txt', '/sitemap.xml', ...docRoutes]
    }
  },

  compatibilityDate: '2026-10-01',

  hooks: {
    'content:file:beforeParse'(ctx: { file: { body: string } }) {
      if (typeof ctx.file.body === 'string') {
        ctx.file.body = rewriteDocLinks(ctx.file.body)
      }
    }
  }
})
