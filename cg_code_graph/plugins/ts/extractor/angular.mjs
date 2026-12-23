// Angular facts for the TypeScript extractor.
//
// Components, NgModules, the router (provideRouter / RouterModule), HttpClient, inject(),
// interceptors, bootstrapApplication and TestBed / HttpTestingController. Templates (.html and
// inline) are scanned in Python. Values are described with the checker; nothing is executed.
import fs from 'node:fs'
import nodePath from 'node:path'

const HTTP_VERBS = new Set(['get', 'post', 'put', 'patch', 'delete', 'head', 'options', 'request'])
const GUARD_KEYS = ['canActivate', 'canMatch', 'canDeactivate', 'canActivateChild']

export function collectAngular(X) {
  const { ts, checker, sourceFiles, rel, realFile, lineOf, declId, resolveSymbol, unwrap, objProp,
    evalStr, fileNode, testFiles, cfg } = X
  const empty = { components: [], modules: [], injectables: [], tokens: [], providers: [], injects: [],
    routes: [], nav: [], http: [], interceptors: [], bootstrap: [], tests: [], environment: {} }
  if (!cfg.angular) return empty

  const components = [], modules = [], injectables = [], tokens = [], providers = [], injects = []
  const routes = [], nav = [], http = [], interceptors = [], bootstrap = [], tests = []
  const environment = readEnvironments(cfg.root)
  const classById = new Map()

  function isTest(sf) { return testFiles && testFiles.has(realFile(sf)) }
  function lastName(name) {
    if (!name) return ''
    const s = String(name)
    const i = s.lastIndexOf('.')
    return i >= 0 ? s.slice(i + 1) : s
  }
  function decorators(n) {
    try { return (ts.getDecorators ? ts.getDecorators(n) : n.decorators) || [] } catch { return [] }
  }
  function decoCall(d) {
    const e = d.expression
    if (ts.isCallExpression(e)) return { name: lastName(e.expression.getText()), args: e.arguments, node: e }
    return { name: lastName(e.getText()), args: [], node: e }
  }
  function strLit(e) {
    e = unwrap(e)
    return e && ts.isStringLiteralLike(e) ? e.text : null
  }
  function nodeId(expr) {
    expr = unwrap(expr)
    if (!expr) return null
    if (declId.has(expr)) return declId.get(expr)
    if (ts.isIdentifier(expr) || ts.isPropertyAccessExpression(expr)) {
      try {
        const sym = checker.getSymbolAtLocation(ts.isPropertyAccessExpression(expr) ? expr.name : expr)
        const res = sym && resolveSymbol(sym)
        if (res && res.id) return res.id
      } catch { /* unresolved */ }
    }
    return null
  }
  function identName(expr) {
    expr = unwrap(expr)
    if (!expr) return null
    if (ts.isIdentifier(expr)) return expr.text
    if (ts.isPropertyAccessExpression(expr)) return expr.name.text
    return null
  }
  function resolveRel(spec, fromReal) {
    if (!spec || !fromReal) return null
    const base = spec.startsWith('.') ? nodePath.resolve(nodePath.dirname(fromReal), spec)
      : nodePath.resolve(cfg.root || '.', spec)
    for (const ext of ['', '.ts', '.tsx', '.js', '.mjs', '/index.ts', '/index.js']) {
      const abs = base + ext
      if (fs.existsSync(abs) && fs.statSync(abs).isFile()) return abs
    }
    return null
  }
  function importPathOf(expr) {
    expr = unwrap(expr)
    if (!expr) return null
    if (ts.isCallExpression(expr) && expr.expression.kind === ts.SyntaxKind.ImportKeyword
        && expr.arguments[0] && ts.isStringLiteralLike(expr.arguments[0]))
      return expr.arguments[0].text
    return null
  }
  function thenExport(fn) {
    fn = unwrap(fn)
    if (!fn) return null
    if (ts.isArrowFunction(fn) || ts.isFunctionExpression(fn)) {
      const body = fn.body
      if (ts.isCallExpression(body) && ts.isPropertyAccessExpression(body.expression)
          && body.expression.name.text === 'then' && body.arguments[0]) {
        const cb = unwrap(body.arguments[0])
        if (cb && (ts.isArrowFunction(cb) || ts.isFunctionExpression(cb))) {
          let ret = cb.body
          if (ts.isBlock(ret)) {
            const r = ret.statements.find(ts.isReturnStatement)
            ret = r && r.expression
          }
          ret = unwrap(ret)
          if (ret && ts.isPropertyAccessExpression(ret)) return ret.name.text
          if (ret && ts.isIdentifier(ret)) return ret.text
        }
      }
      const inner = unwrap(ts.isBlock(body) ? null : body)
      const p = importPathOf(inner) || (inner && ts.isCallExpression(inner) ? importPathOf(inner.expression) : null)
      if (p) return { path: p }
    }
    return null
  }
  function loadTarget(expr, fromReal) {
    expr = unwrap(expr)
    if (!expr) return {}
    // () => import('./x').then(m => m.Y)  or  () => import('./x')
    let fn = expr
    if (ts.isArrowFunction(fn) || ts.isFunctionExpression(fn)) {
      let body = fn.body
      if (ts.isBlock(body)) {
        const r = body.statements.find(ts.isReturnStatement)
        body = r && r.expression
      }
      body = unwrap(body)
      let spec = importPathOf(body)
      let exp = null
      if (!spec && body && ts.isCallExpression(body) && ts.isPropertyAccessExpression(body.expression)
          && body.expression.name.text === 'then') {
        spec = importPathOf(body.expression.expression)
        const t = thenExport(fn)
        if (typeof t === 'string') exp = t
      }
      if (spec) {
        const abs = resolveRel(spec, fromReal)
        return { file: abs ? rel(abs) : spec, export: exp, abs }
      }
    }
    const id = nodeId(expr)
    return { id, name: identName(expr), file: declFileOf(expr) }
  }
  function declFileOf(expr) {
    expr = unwrap(expr)
    if (!expr) return null
    try {
      if (ts.isIdentifier(expr) || ts.isPropertyAccessExpression(expr)) {
        const sym = checker.getSymbolAtLocation(ts.isPropertyAccessExpression(expr) ? expr.name : expr)
        const d = sym && (sym.declarations || [])[0]
        if (d) return rel(realFile(d.getSourceFile()))
      }
    } catch { /* ignore */ }
    return expr.getSourceFile ? rel(realFile(expr.getSourceFile())) : null
  }
  function classIdOfExport(abs, exp) {
    if (!abs) return null
    const sf = sourceFiles.find(s => realFile(s) === abs || nodePath.resolve(realFile(s)) === nodePath.resolve(abs))
    if (!sf) return exp ? `class:${rel(abs)}#${exp}` : null
    for (const st of sf.statements) {
      if (ts.isClassDeclaration(st) && st.name && (!exp || st.name.text === exp) && declId.has(st))
        return declId.get(st)
      if (ts.isVariableStatement(st) && exp) {
        for (const d of st.declarationList.declarations) {
          if (ts.isIdentifier(d.name) && d.name.text === exp && d.initializer) {
            const id = nodeId(d.initializer)
            if (id) return id
          }
        }
      }
    }
    return exp ? `class:${rel(abs)}#${exp}` : null
  }
  function findExportedArray(abs, exp) {
    if (!abs) return null
    const sf = sourceFiles.find(s => nodePath.resolve(realFile(s)) === nodePath.resolve(abs))
    if (!sf) return null
    for (const st of sf.statements) {
      if (ts.isVariableStatement(st)) {
        for (const d of st.declarationList.declarations) {
          if (ts.isIdentifier(d.name) && (!exp || d.name.text === exp) && d.initializer) {
            const init = unwrap(d.initializer)
            if (ts.isArrayLiteralExpression(init)) return { arr: init, sf }
          }
        }
      }
      if ((!exp || exp === 'default') && ts.isExportAssignment(st) && !st.isExportEquals) {
        const init = unwrap(st.expression)
        if (init && ts.isArrayLiteralExpression(init)) return { arr: init, sf }
        if (init && ts.isIdentifier(init)) {
          const found = findExportedArray(abs, init.text)
          if (found) return found
        }
      }
    }
    return null
  }
  function namesOf(expr) {
    expr = unwrap(expr)
    if (!expr) return []
    if (ts.isArrayLiteralExpression(expr))
      return expr.elements.map(e => identName(e) || (nodeId(e) || '').split('#').pop()).filter(Boolean)
    const n = identName(expr)
    return n ? [n] : []
  }
  function idsOf(expr) {
    expr = unwrap(expr)
    if (!expr) return []
    if (ts.isArrayLiteralExpression(expr)) return expr.elements.map(e => nodeId(e)).filter(Boolean)
    const id = nodeId(expr)
    return id ? [id] : []
  }
  function templateOf(meta, sf) {
    const t = objProp(meta, 'template')
    if (t) {
      const u = unwrap(t)
      if (ts.isStringLiteralLike(u) || ts.isNoSubstitutionTemplateLiteral(u)) {
        const start = u.getStart(sf)
        const line = sf.getLineAndCharacterOfPosition(start).line + 1
        // the opening quote / backtick is on `line`; content starts after it
        return { inline: u.text, file: rel(realFile(sf)), line, col: sf.getLineAndCharacterOfPosition(start).character }
      }
      if (ts.isTemplateExpression(u)) {
        const start = u.getStart(sf)
        return { inline: u.getText().slice(1, -1), file: rel(realFile(sf)),
          line: sf.getLineAndCharacterOfPosition(start).line + 1 }
      }
    }
    const url = objProp(meta, 'templateUrl')
    const p = url && strLit(url)
    if (p) {
      const abs = nodePath.resolve(nodePath.dirname(realFile(sf)), p)
      return { templateUrl: fs.existsSync(abs) ? rel(abs) : p.replace(/^\.\//, '') }
    }
    return {}
  }
  function selectorOf(meta) {
    const s = objProp(meta, 'selector')
    return s ? strLit(s) : null
  }
  function collectProviders(expr, owner, file, line) {
    expr = unwrap(expr)
    if (!expr) return
    if (ts.isArrayLiteralExpression(expr)) {
      for (const el of expr.elements) collectProviders(el, owner, file, line)
      return
    }
    if (ts.isObjectLiteralExpression(expr)) {
      const provide = objProp(expr, 'provide')
      const token = provide ? (nodeId(provide) || identName(provide)) : null
      const useClass = objProp(expr, 'useClass')
      const useExisting = objProp(expr, 'useExisting')
      const useFactory = objProp(expr, 'useFactory')
      const useValue = objProp(expr, 'useValue')
      let impl = null, via = 'class'
      if (useClass) { impl = nodeId(useClass); via = 'useClass' }
      else if (useExisting) { impl = nodeId(useExisting); via = 'useExisting' }
      else if (useFactory) {
        via = 'useFactory'
        const f = unwrap(useFactory)
        if (f && (ts.isArrowFunction(f) || ts.isFunctionExpression(f))) {
          const body = f.body
          const visit = n => {
            if (impl) return
            if (ts.isNewExpression(n)) impl = nodeId(n.expression)
            ts.forEachChild(n, visit)
          }
          visit(body)
        }
      } else if (useValue) via = 'useValue'
      else if (provide) { impl = nodeId(provide); via = 'class' }
      providers.push({ owner, token, token_name: provide ? identName(provide) : null, impl, via,
        file, line: lineOf(expr, expr.getSourceFile()) })
      if (provide && /HTTP_INTERCEPTORS/.test(provide.getText()) && (useClass || useExisting)) {
        const ic = useClass || useExisting
        interceptors.push({ name: identName(ic), id: nodeId(ic), file, line: lineOf(expr, expr.getSourceFile()) })
      }
      return
    }
    const id = nodeId(expr)
    if (id) providers.push({ owner, token: id, token_name: identName(expr), impl: id, via: 'class', file, line })
  }

  // ---- environment.ts values (and fileReplacements) ----
  function readEnvironments(root) {
    const out = { values: {}, replacements: [] }
    if (!root) return out
    const files = []
    const walk = (d, depth) => {
      if (depth > 5) return
      let ents = []
      try { ents = fs.readdirSync(d, { withFileTypes: true }) } catch { return }
      for (const e of ents) {
        if (e.name === 'node_modules' || e.name === 'dist' || e.name.startsWith('.')) continue
        const p = nodePath.join(d, e.name)
        if (e.isDirectory()) walk(p, depth + 1)
        else if (/^environment(\..+)?\.ts$/.test(e.name)) files.push(p)
      }
    }
    walk(root, 0)
    for (const f of files) {
      const txt = fs.readFileSync(f, 'utf8')
      const obj = {}
      const re = /(\w+)\s*:\s*(['"`])([^'"`]*)\2/g
      let m
      while ((m = re.exec(txt))) obj[m[1]] = m[3]
      out.values[nodePath.relative(root, f).split(nodePath.sep).join('/')] = obj
    }
    const aj = nodePath.join(root, 'angular.json')
    if (fs.existsSync(aj)) {
      try {
        const raw = fs.readFileSync(aj, 'utf8')
        const re = /"replace"\s*:\s*"([^"]+)"\s*,\s*"with"\s*:\s*"([^"]+)"/g
        let m
        while ((m = re.exec(raw))) out.replacements.push({ replace: m[1], with: m[2] })
        const re2 = /"with"\s*:\s*"([^"]+)"\s*,\s*"replace"\s*:\s*"([^"]+)"/g
        while ((m = re2.exec(raw))) out.replacements.push({ replace: m[2], with: m[1] })
      } catch { /* ignore */ }
    }
    return out
  }
  function envLookup(key) {
    const vals = []
    for (const obj of Object.values(environment.values || {})) {
      if (obj && obj[key] != null && !vals.includes(obj[key])) vals.push(obj[key])
    }
    return vals
  }
  function substEnv(url) {
    if (!url) return [url]
    let vals = [url]
    const re = /\{(?:environment\.)?(\w+)\}/g
    let m
    const keys = []
    while ((m = re.exec(url))) keys.push(m[1])
    for (const k of keys) {
      const found = envLookup(k)
      if (!found.length) continue
      const next = []
      for (const v of vals) for (const f of found) next.push(v.replace(new RegExp(`\\{(?:environment\\.)?${k}\\}`, 'g'), f))
      vals = next
    }
    return vals
  }

  function isHttpClientRecv(expr, sf) {
    expr = unwrap(expr)
    if (!expr) return false
    try {
      const t = checker.getTypeAtLocation(expr)
      const s = checker.typeToString(t)
      if (/\bHttpClient\b/.test(s)) return true
    } catch { /* no type */ }
    // constructor param / field typed HttpClient, or inject(HttpClient)
    const text = expr.getText()
    if (/\bhttp\b/i.test(text) || /HttpClient/.test(text)) {
      // confirm the file imports HttpClient or the class injects it
      if (/HttpClient/.test(sf.text) || /@angular\/common\/http/.test(sf.text)) return true
    }
    try {
      const sym = ts.isPropertyAccessExpression(expr)
        ? checker.getSymbolAtLocation(expr.name) : checker.getSymbolAtLocation(expr)
      const d = sym && (sym.declarations || [])[0]
      if (d) {
        const dt = d.type && d.type.getText()
        if (dt && /HttpClient/.test(dt)) return true
        if (d.initializer) {
          const init = unwrap(d.initializer)
          if (ts.isCallExpression(init) && identName(init.expression) === 'inject'
              && init.arguments[0] && /HttpClient/.test(init.arguments[0].getText())) return true
        }
      }
    } catch { /* ignore */ }
    return false
  }

  function fieldInit(cls, name) {
    if (!cls || !name) return null
    for (const m of cls.members || []) {
      if (ts.isPropertyDeclaration(m) && m.name && m.name.getText() === name && m.initializer)
        return m.initializer
    }
    return null
  }
  function urlOf(expr, cls, sf, depth = 0) {
    expr = unwrap(expr)
    if (!expr || depth > 8) return { urls: ['{?}'], conf: 'resolved' }
    if (ts.isPropertyAccessExpression(expr) && expr.expression.kind === ts.SyntaxKind.ThisKeyword) {
      const init = fieldInit(cls, expr.name.text)
      if (init) return urlOf(init, cls, sf, depth + 1)
    }
    if (ts.isIdentifier(expr)) {
      const init = fieldInit(cls, expr.text)
      if (init) return urlOf(init, cls, sf, depth + 1)
    }
    if (ts.isTemplateExpression(expr)) {
      const head = urlOf({ text: expr.head.text, _lit: true }, cls, sf, depth + 1)
      // manual fold so this.base inside ${} is resolved
      let vals = [expr.head.text], conf = 'exact'
      for (const sp of expr.templateSpans) {
        const inner = unwrap(sp.expression)
        let piece
        if (ts.isPropertyAccessExpression(inner) && inner.expression.kind === ts.SyntaxKind.ThisKeyword) {
          piece = urlOf(inner, cls, sf, depth + 1)
        } else if (ts.isPropertyAccessExpression(inner) && ts.isIdentifier(inner.expression)
                   && inner.expression.text === 'environment') {
          const found = envLookup(inner.name.text)
          piece = found.length ? { urls: found, conf: 'exact' } : { urls: ['{' + inner.name.text + '}'], conf: 'resolved' }
        } else {
          try {
            const v = evalStr(inner)
            let u = (v.vals || []).map(x => String(x).replace(/\u0001/g, '{').replace(/\u0002/g, '}'))
            u = u.flatMap(substEnv)
            if (!u.length || u.every(x => /^\{[^{}]+\}$/.test(x))) {
              const nested = urlOf(inner, cls, sf, depth + 1)
              if (nested.urls.length && !nested.urls.every(x => x === '{?}')) piece = nested
              else piece = { urls: u.length ? u : ['{?}'], conf: v.conf || 'resolved' }
            } else piece = { urls: u, conf: v.conf || 'exact' }
          } catch {
            piece = urlOf(inner, cls, sf, depth + 1)
          }
        }
        if (piece.conf !== 'exact') conf = 'resolved'
        const next = []
        for (const a of vals) for (const b of piece.urls) next.push(a + b + sp.literal.text)
        vals = next
      }
      vals = [...new Set(vals.flatMap(substEnv))]
      return { urls: vals, conf }
    }
    if (expr._lit) return { urls: [expr.text], conf: 'exact' }
    try {
      const v = evalStr(expr)
      let urls = (v.vals || []).map(u => String(u).replace(/\u0001/g, '{').replace(/\u0002/g, '}'))
      urls = urls.flatMap(substEnv)
      urls = urls.flatMap(u => substEnv(u.replace(/\{environment\.(\w+)\}/g, '{$1}')))
      urls = [...new Set(urls.filter(Boolean))]
      if (urls.length && !urls.every(u => u.includes('{base}') || u === '{?}'))
        return { urls, conf: v.conf || 'resolved' }
    } catch { /* fall through */ }
    const raw = expr.getText ? expr.getText() : String(expr.text || '')
    return { urls: substEnv(raw.replace(/\$\{([^}]+)\}/g, (_, x) => `{${x.split('.').pop()}}`)), conf: 'resolved' }
  }

  function enclosingClass(n) {
    let c = n
    while (c) {
      if (ts.isClassDeclaration(c) || ts.isClassExpression(c)) return c
      c = c.parent
    }
    return null
  }
  function enclosingFnId(n, sf) {
    let c = n.parent
    while (c) {
      if (declId.has(c)) return declId.get(c)
      if (ts.isSourceFile(c)) break
      c = c.parent
    }
    return fileNode.get(realFile(sf))
  }

  function joinPath(parent, path) {
    if (path == null) path = ''
    path = String(path)
    if (path === '**') {
      const base = !parent || parent === '/' ? '' : parent.replace(/\/$/, '')
      return (base + '/**') || '/**'
    }
    if (path.startsWith('/')) return path.replace(/\/+$/, '') || '/'
    const base = !parent || parent === '/' ? '' : parent.replace(/\/$/, '')
    if (!path) return base || '/'
    return (base + '/' + path).replace(/\/+/g, '/')
  }

  function walkRoutes(arr, parentPath, sf, inherited) {
    if (!arr || !ts.isArrayLiteralExpression(arr)) return
    const file = rel(realFile(sf))
    for (const el of arr.elements) {
      const o = unwrap(el)
      if (!o || !ts.isObjectLiteralExpression(o)) continue
      const pathLit = objProp(o, 'path')
      const path = pathLit != null ? (strLit(pathLit) ?? '') : ''
      const full = joinPath(parentPath, path)
      const line = lineOf(o, sf)
      const guards = []
      for (const k of GUARD_KEYS) {
        const g = objProp(o, k)
        if (g) guards.push(...namesOf(g))
      }
      const resolvers = []
      const res = objProp(o, 'resolve')
      if (res && ts.isObjectLiteralExpression(unwrap(res))) {
        for (const p of unwrap(res).properties) {
          if (ts.isPropertyAssignment(p)) resolvers.push(...namesOf(p.initializer))
        }
      }
      const redirect = objProp(o, 'redirectTo')
      const loadC = objProp(o, 'loadComponent')
      const loadCh = objProp(o, 'loadChildren')
      const comp = objProp(o, 'component')
      let component = null, component_file = null
      if (comp) {
        component = nodeId(comp)
        component_file = declFileOf(comp)
        if (component && component.includes('#')) {
          const f = component.split(':').slice(1).join(':').split('#')[0]
          if (f) component_file = f
        }
      } else if (loadC) {
        const t = loadTarget(loadC, realFile(sf))
        component_file = t.file
        component = t.id || classIdOfExport(t.abs, t.export)
      }
      const rec = {
        path: full === '' ? '/' : full,
        raw: path,
        file, line,
        component, component_file,
        guards: [...new Set([...(inherited.guards || []), ...guards])],
        resolvers: [...new Set([...(inherited.resolvers || []), ...resolvers])],
        guard_ids: idsOf(objProp(o, 'canActivate') || objProp(o, 'canMatch')),
        resolver_ids: [],
        redirect: redirect ? (strLit(redirect) ?? redirect.getText()) : null,
        catch_all: path === '**',
      }
      if (res && ts.isObjectLiteralExpression(unwrap(res))) {
        for (const p of unwrap(res).properties) {
          if (ts.isPropertyAssignment(p)) rec.resolver_ids.push(...idsOf(p.initializer))
        }
      }
      if (component || rec.redirect || rec.catch_all) routes.push(rec)

      const children = objProp(o, 'children')
      if (children) walkRoutes(unwrap(children), full === '/' ? '' : full, sf, rec)
      if (loadCh) {
        const t = loadTarget(loadCh, realFile(sf))
        if (t.abs) {
          const found = findExportedArray(t.abs, t.export)
          if (found) walkRoutes(found.arr, full === '/' ? '' : full, found.sf, rec)
          else {
            const child = findForChild(t.abs)
            if (child) {
              forChildWalked.add(child.file)
              walkRoutes(child.arr, full === '/' ? '' : full, child.sf, rec)
            }
          }
        }
      }
    }
  }

  function arrayFromArg(arg, sf) {
    arg = unwrap(arg)
    if (!arg) return null
    if (ts.isArrayLiteralExpression(arg)) return { arr: arg, sf }
    if (ts.isIdentifier(arg)) {
      try {
        const sym = checker.getSymbolAtLocation(arg)
        const d = sym && (sym.declarations || [])[0]
        if (d && ts.isVariableDeclaration(d) && d.initializer) {
          const init = unwrap(d.initializer)
          if (ts.isArrayLiteralExpression(init)) return { arr: init, sf: d.getSourceFile() }
        }
        if (d && (ts.isImportSpecifier(d) || ts.isImportClause(d))) {
          let imp = d
          while (imp && !ts.isImportDeclaration(imp)) imp = imp.parent
          const spec = imp && ts.isStringLiteral(imp.moduleSpecifier) ? imp.moduleSpecifier.text : null
          const abs = spec && resolveRel(spec, realFile(sf))
          const exp = ts.isImportSpecifier(d) ? (d.propertyName || d.name).text : arg.text
          return abs && findExportedArray(abs, exp)
        }
      } catch { /* ignore */ }
    }
    return null
  }

  // forChild arrays, keyed by the file that registers them (walked with the loadChildren prefix)
  const forChildByFile = new Map()
  const forChildWalked = new Set()
  function collectForChild(sf) {
    const visit = (n) => {
      if (ts.isCallExpression(n)) {
        const callee = unwrap(n.expression)
        if (identName(callee) === 'forChild') {
          const recv = ts.isPropertyAccessExpression(callee) ? callee.expression.getText() : ''
          if (/RouterModule/.test(recv) && n.arguments[0]) {
            const found = arrayFromArg(n.arguments[0], sf)
            if (found) forChildByFile.set(nodePath.resolve(realFile(sf)), found)
          }
        }
      }
      ts.forEachChild(n, visit)
    }
    visit(sf)
  }
  for (const sf of sourceFiles) collectForChild(sf)

  function findForChild(abs) {
    if (!abs) return null
    const key = nodePath.resolve(abs)
    if (forChildByFile.has(key)) return { ...forChildByFile.get(key), file: key }
    const sf = sourceFiles.find(s => nodePath.resolve(realFile(s)) === key)
    if (!sf) return null
    for (const st of sf.statements) {
      if (!ts.isClassDeclaration(st)) continue
      const decs = decorators(st).map(decoCall)
      const mod = decs.find(d => d.name === 'NgModule')
      const meta = mod && mod.args[0] && unwrap(mod.args[0])
      const im = meta && ts.isObjectLiteralExpression(meta) && objProp(meta, 'imports')
      if (!im) continue
      const arr = unwrap(im)
      if (!arr || !ts.isArrayLiteralExpression(arr)) continue
      for (const el of arr.elements) {
        const id = nodeId(el)
        const file = declFileOf(el)
        if (!file) continue
        const childAbs = nodePath.resolve(cfg.root || '.', file)
        const hit = forChildByFile.get(childAbs)
        if (hit) return { ...hit, file: childAbs }
      }
    }
    return null
  }

  // ---- walk source ----
  for (const sf of sourceFiles) {
    const real = realFile(sf), r = rel(real)
    const testSf = isTest(sf)
    const visit = (n) => {
      // classes
      if (ts.isClassDeclaration(n) && n.name) {
        const id = declId.get(n)
        classById.set(id, n)
        const decs = decorators(n).map(decoCall)
        const comp = decs.find(d => d.name === 'Component')
        const mod = decs.find(d => d.name === 'NgModule')
        const inj = decs.find(d => d.name === 'Injectable')
        const dir = decs.find(d => d.name === 'Directive' || d.name === 'Pipe')
        if (comp) {
          const meta = comp.args[0] && unwrap(comp.args[0])
          const info = {
            id, name: n.name.text, file: r, line: lineOf(n, sf),
            selector: meta && ts.isObjectLiteralExpression(meta) ? selectorOf(meta) : null,
            standalone: true,
            ...(meta && ts.isObjectLiteralExpression(meta) ? templateOf(meta, sf) : {}),
            imports: [],
          }
          if (meta && ts.isObjectLiteralExpression(meta)) {
            const st = objProp(meta, 'standalone')
            if (st && unwrap(st).kind === ts.SyntaxKind.FalseKeyword) info.standalone = false
            const im = objProp(meta, 'imports')
            if (im) info.imports = idsOf(im)
            const pr = objProp(meta, 'providers')
            if (pr) collectProviders(pr, id, r, info.line)
          }
          components.push(info)
        }
        if (mod) {
          const meta = mod.args[0] && unwrap(mod.args[0])
          const info = { id, name: n.name.text, file: r, line: lineOf(n, sf),
            declarations: [], imports: [], providers: [], bootstrap: [] }
          if (meta && ts.isObjectLiteralExpression(meta)) {
            for (const role of ['declarations', 'imports', 'exports', 'bootstrap']) {
              const v = objProp(meta, role)
              if (v) info[role] = idsOf(v)
            }
            const pr = objProp(meta, 'providers')
            if (pr) {
              info.providers = idsOf(pr)
              collectProviders(pr, id, r, info.line)
            }
            const bs = objProp(meta, 'bootstrap')
            if (bs) {
              for (const bid of idsOf(bs)) bootstrap.push({ id: bid, file: r, line: info.line, via: 'NgModule' })
            }
          }
          modules.push(info)
        }
        if (inj) {
          const meta = inj.args[0] && unwrap(inj.args[0])
          let providedIn = null
          if (meta && ts.isObjectLiteralExpression(meta)) {
            const p = objProp(meta, 'providedIn')
            providedIn = p ? (strLit(p) || identName(p)) : null
          }
          injectables.push({ id, name: n.name.text, file: r, line: lineOf(n, sf), providedIn })
        }
        if (dir) { /* directives / pipes: selector still useful for templates */ 
          const meta = dir.args[0] && unwrap(dir.args[0])
          if (meta && ts.isObjectLiteralExpression(meta) && selectorOf(meta)) {
            components.push({ id, name: n.name.text, file: r, line: lineOf(n, sf),
              selector: selectorOf(meta), standalone: true, directive: true, imports: [] })
          }
        }
        // constructor DI
        if (!testSf) {
          for (const m of n.members || []) {
            if (ts.isConstructorDeclaration(m)) {
              for (const p of m.parameters || []) {
                const tok = p.type ? nodeId(p.type) : null
                const tname = p.type ? lastName(p.type.getText()) : null
                if (tok || tname) injects.push({ owner: id, token: tok, token_name: tname,
                  file: r, line: lineOf(p, sf), via: 'constructor' })
              }
            }
            if (ts.isPropertyDeclaration(m) && m.initializer) {
              const init = unwrap(m.initializer)
              if (ts.isCallExpression(init) && identName(init.expression) === 'inject' && init.arguments[0]) {
                injects.push({ owner: id, token: nodeId(init.arguments[0]), token_name: identName(init.arguments[0]),
                  file: r, line: lineOf(init, sf), via: 'inject' })
              }
            }
          }
        }
      }

      // InjectionToken
      if (ts.isVariableDeclaration(n) && n.initializer) {
        const init = unwrap(n.initializer)
        if (ts.isNewExpression(init) && identName(init.expression) === 'InjectionToken') {
          const id = declId.get(n) || (n.name && ts.isIdentifier(n.name) ? `constant:${r}#${n.name.text}` : null)
          tokens.push({ id, name: n.name && ts.isIdentifier(n.name) ? n.name.text : null, file: r, line: lineOf(n, sf) })
        }
      }

      if (ts.isCallExpression(n)) {
        const callee = unwrap(n.expression)
        const cname = identName(callee)
        const line = lineOf(n, sf)

        if (cname === 'bootstrapApplication' && n.arguments[0]) {
          const id = nodeId(n.arguments[0])
          if (id) bootstrap.push({ id, file: r, line, via: 'bootstrapApplication' })
          if (n.arguments[1]) {
            const cfgArg = unwrap(n.arguments[1])
            if (ts.isObjectLiteralExpression(cfgArg)) {
              const pr = objProp(cfgArg, 'providers')
              if (pr) collectProviders(pr, id, r, line)
            }
          }
        }
        if (cname === 'provideRouter' && n.arguments[0]) {
          const found = arrayFromArg(n.arguments[0], sf)
          if (found) walkRoutes(found.arr, '', found.sf, {})
        }
        if (cname === 'forRoot') {
          const recv = ts.isPropertyAccessExpression(callee) ? callee.expression.getText() : ''
          if (/RouterModule/.test(recv) && n.arguments[0]) {
            const found = arrayFromArg(n.arguments[0], sf)
            if (found) walkRoutes(found.arr, '', found.sf, {})
          }
        }
        if (cname === 'provideHttpClient' || cname === 'withInterceptors' || cname === 'withInterceptorsFromDi') {
          const visitP = (e) => {
            e = unwrap(e)
            if (!e) return
            if (ts.isArrayLiteralExpression(e)) { e.elements.forEach(visitP); return }
            if (ts.isCallExpression(e)) {
              const nm = identName(e.expression)
              if (nm === 'withInterceptors' && e.arguments[0]) visitP(e.arguments[0])
              e.arguments.forEach(visitP)
              return
            }
            const name = identName(e)
            if (name && name !== 'withInterceptors' && name !== 'withInterceptorsFromDi')
              interceptors.push({ name, id: nodeId(e), file: r, line })
          }
          n.arguments.forEach(visitP)
        }
        if ((cname === 'navigate' || cname === 'navigateByUrl') && n.arguments[0] && !testSf) {
          const recv = ts.isPropertyAccessExpression(callee) ? callee.expression.getText() : ''
          if (/router/i.test(recv) || cname === 'navigateByUrl' || /Router/.test(sf.text)) {
            let relative = false
            if (n.arguments[1] && ts.isObjectLiteralExpression(unwrap(n.arguments[1]))
                && objProp(unwrap(n.arguments[1]), 'relativeTo')) relative = true
            const locs = []
            if (!relative) {
              if (cname === 'navigateByUrl') {
                const u = urlOf(n.arguments[0], enclosingClass(n), sf)
                for (const v of u.urls) locs.push({ kind: 'path', value: v.startsWith('/') ? v : '/' + v, conf: u.conf })
              } else {
                const a0 = unwrap(n.arguments[0])
                if (ts.isArrayLiteralExpression(a0)) {
                  const parts = []
                  for (const el of a0.elements) {
                    const s = strLit(el)
                    if (s != null) parts.push(s.replace(/^\//, ''))
                    else {
                      const u = urlOf(el, enclosingClass(n), sf)
                      parts.push((u.urls[0] || '{}').replace(/^\//, ''))
                    }
                  }
                  const joined = '/' + parts.filter(Boolean).join('/')
                  locs.push({ kind: 'path', value: joined.replace(/\/+/g, '/'), conf: 'exact' })
                } else {
                  const s = strLit(a0)
                  if (s) locs.push({ kind: 'path', value: s.startsWith('/') ? s : '/' + s, conf: 'exact' })
                }
              }
            }
            nav.push({ src: enclosingFnId(n, sf), file: r, line, via: 'navigate', locs, relative: relative || undefined })
          }
        }
        if (cname === 'inject' && n.arguments[0] && !testSf) {
          injects.push({ owner: enclosingFnId(n, sf), token: nodeId(n.arguments[0]),
            token_name: identName(n.arguments[0]), file: r, line, via: 'inject' })
        }
        // HttpClient
        if (ts.isPropertyAccessExpression(callee) && HTTP_VERBS.has(callee.name.text)
            && isHttpClientRecv(callee.expression, sf)) {
          let method = callee.name.text.toUpperCase()
          let urlExpr = n.arguments[0]
          if (callee.name.text === 'request') {
            const m0 = n.arguments[0] && strLit(n.arguments[0])
            method = (m0 || 'GET').toUpperCase()
            urlExpr = n.arguments[1]
          }
          const cls = enclosingClass(n)
          const u = urlOf(urlExpr, cls, sf)
          http.push({
            src: enclosingFnId(n, sf), file: r, line, client: 'angular-http', method,
            urls: u.urls, url_conf: u.conf, base: null, base_conf: 'exact',
            expr: urlExpr ? urlExpr.getText().slice(0, 160) : null, test: testSf || undefined,
          })
        }
        // tests
        if (testSf && cname === 'createComponent' && n.arguments[0]) {
          tests.push({ kind: 'createComponent', src: enclosingFnId(n, sf), target: nodeId(n.arguments[0]),
            name: identName(n.arguments[0]), file: r, line })
        }
        if (testSf && (cname === 'expectOne' || cname === 'expectNone') && n.arguments[0]) {
          const u = urlOf(n.arguments[0], enclosingClass(n), sf)
          tests.push({ kind: 'expectOne', src: enclosingFnId(n, sf), urls: u.urls, file: r, line,
            method: null })
        }
      }
      ts.forEachChild(n, visit)
    }
    visit(sf)
  }

  // Eager RouterModule.forChild tables that no loadChildren parent claimed keep their own paths.
  for (const [file, found] of forChildByFile) {
    if (!forChildWalked.has(file)) walkRoutes(found.arr, '', found.sf, {})
  }

  return { components, modules, injectables, tokens, providers, injects, routes, nav, http,
    interceptors, bootstrap, tests, environment }
}
