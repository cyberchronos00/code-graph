export default defineAppConfig({
  ui: {
    colors: {
      primary: 'cg-lime',
      secondary: 'cg-violet',
      neutral: 'zinc'
    },
    contentToc: {
      slots: {
        link: 'group relative text-sm flex items-start rounded-sm outline-primary/25 focus-visible:outline-3 py-1',
        linkText: 'whitespace-normal leading-snug'
      }
    },
    prose: {
      code: {
        base: 'px-1.5 py-0.5 text-sm font-mono font-medium rounded-md inline overflow-wrap-anywhere'
      },
      a: {
        base: 'text-primary font-medium underline decoration-primary/40 underline-offset-3 hover:decoration-primary focus-visible:rounded-xs outline-primary/25 focus-visible:outline-3'
      }
    }
  },
  seo: {
    siteName: 'code-graph'
  },
  header: {
    title: 'code-graph',
    to: '/',
    search: true,
    colorMode: true,
    links: [{
      icon: 'i-simple-icons-github',
      to: 'https://github.com/cyberchronos00/code-graph',
      target: '_blank',
      'aria-label': 'code-graph on GitHub'
    }]
  },
  toc: {
    title: 'On this page',
    bottom: {
      title: 'Source',
      edit: 'https://github.com/cyberchronos00/code-graph/edit/main',
      links: [{
        icon: 'i-lucide-star',
        label: 'Star on GitHub',
        to: 'https://github.com/cyberchronos00/code-graph',
        target: '_blank'
      }]
    }
  }
})
