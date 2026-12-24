/* URL hash encode / decode for the code-graph view. Loaded as window.CGHash and by node tests. */
(function (root) {
  'use strict'
  const KEYS = ['mode', 'spec', 'depth', 'layout', 'theme', 'select', 'expand', 'sinks', 'min_conf', 'focus', 'pad', 'hl', 'verify']

  function decode (hash) {
    const raw = String(hash || '').replace(/^#/, '')
    const p = new URLSearchParams(raw)
    const specs = p.getAll('spec').filter(Boolean)
    const depth = p.get('depth')
    const layout = p.get('layout')
    return {
      mode: p.get('mode') || '',
      specs,
      spec: specs[0] || '',
      depth: depth ? Math.max(1, Math.min(4, Number(depth) || 4)) : null,
      layout: layout === 'breadthfirst' ? 'layered' : (layout || ''),
      theme: p.get('theme') || '',
      select: p.get('select') || '',
      expand: p.get('expand') ? p.get('expand').split('|').filter(Boolean) : [],
      sinks: p.get('sinks') || '',
      min_conf: p.get('min_conf') || '',
      focus: p.get('focus') || '',
      pad: p.get('pad') || '',
      hl: p.get('hl'),
      verify: p.get('verify') || '',
      raw: p
    }
  }

  function encode (state) {
    const s = state || {}
    const p = new URLSearchParams()
    if (s.mode) p.set('mode', s.mode)
    const specs = s.specs || (s.spec ? [s.spec] : [])
    for (const spec of specs) if (spec) p.append('spec', spec)
    if (s.depth) p.set('depth', String(s.depth))
    if (s.layout && s.layout !== 'auto') p.set('layout', s.layout)
    if (s.theme && s.theme !== 'auto') p.set('theme', s.theme)
    if (s.select) p.set('select', s.select)
    if (s.expand && s.expand.length) p.set('expand', Array.isArray(s.expand) ? s.expand.join('|') : String(s.expand))
    if (s.sinks) p.set('sinks', s.sinks)
    if (s.min_conf) p.set('min_conf', s.min_conf)
    if (s.focus) p.set('focus', s.focus)
    if (s.pad) p.set('pad', s.pad)
    if (s.hl === '0' || s.hl === 0) p.set('hl', '0')
    if (s.verify) p.set('verify', s.verify)
    const q = p.toString()
    return q ? '#' + q : ''
  }

  function roundTrip (hash) {
    return encode(decode(hash))
  }

  const api = { decode, encode, roundTrip, KEYS }
  if (typeof module !== 'undefined' && module.exports) module.exports = api
  else root.CGHash = api
})(typeof window !== 'undefined' ? window : this)
