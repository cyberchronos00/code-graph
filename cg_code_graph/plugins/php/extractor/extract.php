<?php
/**
 * code-graph PHP fact extractor (deterministic, nikic/php-parser v5).
 *
 * Usage: php extract.php <project_root> <file-list.txt> > facts.jsonl
 * Emits one JSON object per file: declarations (classes/methods/props/functions)
 * and in-order "facts" (calls, news, property fetches, assignments, class refs)
 * with symbolic receiver descriptors. Type resolution across files happens in
 * the Python core; this script only resolves names (use statements -> FQCN).
 */
declare(strict_types=1);
require __DIR__ . '/vendor/autoload.php';

use PhpParser\Node;
use PhpParser\Node\Expr;
use PhpParser\Node\Stmt;
use PhpParser\Node\Scalar;
use PhpParser\NodeTraverser;
use PhpParser\NodeVisitor\NameResolver;
use PhpParser\ParserFactory;

ini_set('memory_limit', '2G');
$root = rtrim($argv[1], '/');
$files = array_filter(array_map('trim', file($argv[2])));
$parser = (new ParserFactory())->createForNewestSupportedVersion();
const ROUTE_LOOP_MAX = 64;
$GLOBALS['routeEval'] = false;
$GLOBALS['routeVars'] = [];
$GLOBALS['classLikeCache'] = [];

final class Ctx {
    public ?string $class = null;      // current class FQCN
    public ?string $parent = null;     // parent FQCN
    public array $facts = [];          // collected facts for current function-like
    public array $closureStack = [];   // enclosing call contexts for closures
    public array $ranges = [];         // spl_object_id(node) => [lo, hi) fact-index range of the subtree
    public array $nodeFact = [];       // spl_object_id(call node) => fact index
    public array $routeLoops = [];     // route files: loops around Route:: calls (#184) {line, end, unrolled, reason}
}

function nameStr($n): ?string {
    if ($n instanceof Node\Name) { return $n->toString(); }
    if ($n instanceof Node\Identifier) { return $n->toString(); }
    return null;
}

function resolveSpecial(?string $name, Ctx $c): ?string {
    if ($name === null) return null;
    $l = strtolower($name);
    if ($l === 'self' || $l === 'static') return $c->class;
    if ($l === 'parent') return $c->parent;
    return ltrim($name, '\\');
}

function typeList($t, ?\PhpParser\NameContext $nc = null): array {
    if ($t === null) return [];
    if ($t instanceof Node\NullableType) return typeList($t->type, $nc);
    if ($t instanceof Node\UnionType || $t instanceof Node\IntersectionType) {
        $o = []; foreach ($t->types as $x) { $o = array_merge($o, typeList($x, $nc)); } return $o;
    }
    if ($t instanceof Node\Name) return [ltrim($t->toString(), '\\')];
    if ($t instanceof Node\Identifier) return [$t->toString()];
    return [];
}

/** Split a docblock type on top-level `|` / `&` (commas inside `<...>` stay). */
function docParts(string $s, string $sep = '|&'): array {
    $out = []; $depth = 0; $cur = '';
    $n = strlen($s);
    for ($i = 0; $i < $n; $i++) {
        $ch = $s[$i];
        if ($ch === '<' || $ch === '(') $depth++;
        elseif ($ch === '>' || $ch === ')') $depth = max(0, $depth - 1);
        if ($depth === 0 && str_contains($sep, $ch)) {
            if (trim($cur) !== '') $out[] = trim($cur);
            $cur = '';
        } else {
            $cur .= $ch;
        }
    }
    if (trim($cur) !== '') $out[] = trim($cur);
    return $out;
}

/** `@template T` / `@template T of Foo` names in a docblock. */
function docTemplates(?string $doc): array {
    if (!$doc) return [];
    preg_match_all('/@template\s+([A-Za-z_][A-Za-z0-9_]*)/', $doc, $mm);
    return array_values(array_unique($mm[1]));
}

/** Resolve a docblock type string like "?Collection<int, Product>|Foo[]" into class names.
 *  Generic arguments are kept (`Box<Engine>`), as are `$this` / `static` / `self`, template names (`T`)
 *  and `class-string<T>` (#232). */
function docTypes(string $s, \PhpParser\NameContext $nc): array {
    $out = [];
    foreach (docParts($s) as $part) {
        $part = trim($part, " ?()");
        $part = preg_replace('/\[\]$/', '', $part);
        if ($part === '') continue;
        if (strcasecmp($part, '$this') === 0) { $out[] = '$this'; continue; }
        $head = $part; $inner = null;
        if (preg_match('/^([^<]+)<(.*)>$/s', $part, $m)) {
            $head = trim($m[1]);
            $inner = $m[2];
        }
        $lower = strtolower($head);
        if (in_array($lower, ['self','static'], true)) { $out[] = $lower; continue; }
        if ($lower === 'class-string') {
            $arg = $inner !== null ? (docTypes($inner, $nc)[0] ?? trim($inner)) : '';
            $out[] = $arg !== '' ? "class-string<$arg>" : 'class-string';
            continue;
        }
        if (in_array($lower, ['int','string','bool','float','array','mixed','void','null','callable','iterable','object','false','true','never','resource','list','non-empty-string','positive-int'], true)) {
            continue;
        }
        if (!preg_match('/^\\\\?[A-Za-z_][A-Za-z0-9_\\\\]*$/', $head)) continue;
        $resolved = ltrim($nc->getResolvedClassName(new Node\Name($head))->toString(), '\\');
        if ($inner !== null && trim($inner) !== '') {
            $args = [];
            foreach (docParts($inner, ',') as $a) {
                $dt = docTypes($a, $nc);
                $args[] = $dt[0] ?? trim($a, " ?");
            }
            $resolved .= '<' . implode(',', $args) . '>';
        }
        $out[] = $resolved;
    }
    return $out;
}

function docText($node): ?string {
    $d = $node->getDocComment();
    return $d ? $d->getText() : null;
}

/** Symbolic descriptor of an expression (receiver / argument). */
function desc($e, Ctx $c, int $depth = 0) {
    if ($e === null) return null;
    if ($depth > 12) return ['k' => 'deep'];
    if ($e instanceof Node\Arg) { $e = $e->value; }
    if ($e instanceof Expr\Variable) {
        if (is_string($e->name)) return $e->name === 'this' ? ['k' => 'this'] : ['k' => 'var', 'n' => $e->name];
        return ['k' => 'dynvar'];
    }
    if ($e instanceof Scalar\String_) return ['k' => 'str', 'v' => $e->value];
    if ($e instanceof Scalar\Int_) return ['k' => 'int', 'v' => $e->value];
    if ($e instanceof Scalar\InterpolatedString) {
        $parts = [];
        foreach ($e->parts as $p) {
            if ($p instanceof Node\InterpolatedStringPart) $parts[] = ['k' => 'str', 'v' => $p->value];
            else $parts[] = desc($p, $c, $depth + 1);
        }
        return ['k' => 'interp', 'parts' => $parts];
    }
    if ($e instanceof Expr\BinaryOp\Concat) {
        return ['k' => 'concat', 'l' => desc($e->left, $c, $depth + 1), 'r' => desc($e->right, $c, $depth + 1)];
    }
    if ($e instanceof Expr\PropertyFetch || $e instanceof Expr\NullsafePropertyFetch) {
        return ['k' => 'prop', 'of' => desc($e->var, $c, $depth + 1), 'n' => nameStr($e->name)];
    }
    if ($e instanceof Expr\StaticPropertyFetch) {
        return ['k' => 'sprop', 'class' => resolveSpecial(nameStr($e->class), $c), 'n' => nameStr($e->name)];
    }
    if ($e instanceof Expr\MethodCall || $e instanceof Expr\NullsafeMethodCall) {
        return ['k' => 'mcall', 'of' => desc($e->var, $c, $depth + 1), 'm' => nameStr($e->name), 'args' => argsDesc($e->args, $c, $depth + 1)];
    }
    if ($e instanceof Expr\StaticCall) {
        return ['k' => 'scall', 'class' => resolveSpecial(nameStr($e->class), $c), 'm' => nameStr($e->name), 'args' => argsDesc($e->args, $c, $depth + 1)];
    }
    if ($e instanceof Expr\New_) {
        $args = argsDesc($e->args, $c, $depth + 1);
        if ($e->class instanceof Stmt\Class_) return ['k' => 'new', 'class' => null, 'args' => $args];
        return ['k' => 'new', 'class' => resolveSpecial(nameStr($e->class), $c), 'args' => $args];
    }
    if ($e instanceof Expr\FuncCall) {
        return ['k' => 'func', 'n' => nameStr($e->name), 'args' => argsDesc($e->args, $c, $depth + 1)];
    }
    if ($e instanceof Expr\ClassConstFetch) {
        $cn = nameStr($e->name);
        $cls = resolveSpecial(nameStr($e->class), $c);
        if ($cn === 'class') return ['k' => 'classconst', 'class' => $cls];
        return ['k' => 'const', 'class' => $cls, 'n' => $cn];
    }
    if ($e instanceof Expr\Array_) {
        $items = [];
        foreach ($e->items as $it) {
            if ($it === null) continue;
            $items[] = ['key' => $it->key ? desc($it->key, $c, $depth + 1) : null, 'v' => desc($it->value, $c, $depth + 1)];
            if (count($items) > 60) break;
        }
        return ['k' => 'arr', 'items' => $items];
    }
    if ($e instanceof Expr\Ternary) {
        return ['k' => 'alt', 'op' => $e->if === null ? 'elvis' : 'ternary', 'opts' => [desc($e->if ?? $e->cond, $c, $depth + 1), desc($e->else, $c, $depth + 1)]];  // see skel for conditions
    }
    if ($e instanceof Expr\BinaryOp\Coalesce) {
        return ['k' => 'alt', 'op' => 'coalesce', 'opts' => [desc($e->left, $c, $depth + 1), desc($e->right, $c, $depth + 1)]];
    }
    if ($e instanceof Expr\Cast) return desc($e->expr, $c, $depth + 1);
    if ($e instanceof Expr\Clone_) return desc($e->expr, $c, $depth + 1);
    if ($e instanceof Expr\ArrayDimFetch) {
        return ['k' => 'dim', 'of' => desc($e->var, $c, $depth + 1), 'key' => $e->dim === null ? null : desc($e->dim, $c, $depth + 1)];
    }
    if ($e instanceof Expr\Closure || $e instanceof Expr\ArrowFunction) return ['k' => 'closure'];
    if ($e instanceof Expr\ConstFetch) return ['k' => 'cfetch', 'n' => nameStr($e->name)];
    if ($e instanceof Expr\Match_) {
        $o = []; foreach ($e->arms as $a) { $o[] = desc($a->body, $c, $depth + 1); } return ['k' => 'alt', 'op' => 'match', 'opts' => $o];
    }
    if ($e instanceof Expr\Assign) return desc($e->expr, $c, $depth + 1);
    return ['k' => 'other', 't' => $e->getType()];
}

function argsDesc(array $args, Ctx $c, int $depth = 0): array {
    $o = [];
    foreach ($args as $i => $a) {
        if (!($a instanceof Node\Arg)) { $o[] = ['k' => 'variadic']; continue; }
        $d = desc($a->value, $c, $depth);
        if ($a->name) $d['named'] = $a->name->toString();
        if ($a->unpack) $d['unpack'] = true;
        $o[] = $d;
        if ($i > 12) break;
    }
    return $o;
}

function addFact(Ctx $c, array $f, Node $n): void {
    $f['line'] = $n->getStartLine();
    if (($f['t'] ?? null) === 'call') {
        $c->nodeFact[spl_object_id($n)] = count($c->facts);
        if ($n->getEndLine() > $f['line']) $f['end'] = $n->getEndLine();   // multi-line calls: closure bodies lie inside
    }
    if ($c->closureStack) $f['ctx'] = end($c->closureStack);
    $c->facts[] = $f;
}

/** Walk any node collecting facts; records the fact-index range of every subtree (for gating). */
function walk($node, Ctx $c, \PhpParser\NameContext $nc): void {
    if (is_array($node)) { foreach ($node as $n) walk($n, $c, $nc); return; }
    if (!($node instanceof Node)) return;
    $lo = count($c->facts);
    walkNode($node, $c, $nc);
    $c->ranges[spl_object_id($node)] = [$lo, count($c->facts)];
}

function walkNode(Node $node, Ctx $c, \PhpParser\NameContext $nc): void {
    // nested class-likes are handled at declaration level
    if ($node instanceof Stmt\ClassLike || $node instanceof Stmt\Function_) return;

    // inline @var docblocks
    $doc = $node->getDocComment();
    if ($doc && $node instanceof Stmt && preg_match_all('/@var\s+(\S+)\s+\$(\w+)/', $doc->getText(), $mm, PREG_SET_ORDER)) {
        foreach ($mm as $m) addFact($c, ['t' => 'vartype', 'var' => $m[2], 'types' => docTypes($m[1], $nc), 'src' => 'doc'], $node);
    }

    // #88: property writes that are not a plain `$o->p = v` (those are 'fetch' write facts below). A separate fact
    // type, so framework handlers reading 'fetch' facts (model attributes, relations) see exactly what they saw before.
    $pw = null;
    if ($node instanceof Expr\AssignOp && !($node instanceof Expr\AssignOp\Coalesce)) $pw = [$node->var, 'compound'];
    elseif ($node instanceof Expr\PreInc || $node instanceof Expr\PostInc || $node instanceof Expr\PreDec || $node instanceof Expr\PostDec) $pw = [$node->var, 'compound'];
    elseif (($node instanceof Expr\Assign || $node instanceof Expr\AssignRef || $node instanceof Expr\AssignOp) && $node->var instanceof Expr\ArrayDimFetch) $pw = [$node->var, 'item'];
    if ($pw) {
        $tg = $pw[0];
        while ($tg instanceof Expr\ArrayDimFetch) { $tg = $tg->var; if ($pw[1] === 'compound') $pw[1] = 'item'; }
        if ($tg instanceof Expr\PropertyFetch || $tg instanceof Expr\NullsafePropertyFetch)
            addFact($c, ['t' => 'pwrite', 'recv' => desc($tg->var, $c), 'prop' => nameStr($tg->name), 'via' => $pw[1]], $node);
    }
    if ($node instanceof Stmt\Unset_) {
        foreach ($node->vars as $v) {
            $via = 'unset';
            while ($v instanceof Expr\ArrayDimFetch) { $v = $v->var; $via = 'item'; }
            if ($v instanceof Expr\PropertyFetch || $v instanceof Expr\NullsafePropertyFetch)
                addFact($c, ['t' => 'pwrite', 'recv' => desc($v->var, $c), 'prop' => nameStr($v->name), 'via' => $via], $node);
        }
    }

    if ($node instanceof Expr\Assign || $node instanceof Expr\AssignRef || $node instanceof Expr\AssignOp\Coalesce) {
        $target = $node->var;
        if ($target instanceof Expr\Variable && is_string($target->name)) {
            addFact($c, ['t' => 'assign', 'var' => $target->name, 'expr' => desc($node->expr, $c)], $node);
        } elseif ($target instanceof Expr\PropertyFetch || $target instanceof Expr\NullsafePropertyFetch) {
            addFact($c, ['t' => 'fetch', 'recv' => desc($target->var, $c), 'prop' => nameStr($target->name), 'write' => true, 'expr' => desc($node->expr, $c)], $node);
            walk($target->var, $c, $nc);
            walk($node->expr, $c, $nc);
            return;
        } elseif ($target instanceof Expr\List_ || $target instanceof Expr\Array_) {
            // destructuring: ignore types
        }
    }
    if ($node instanceof Expr\Instanceof_ && $node->expr instanceof Expr\Variable && is_string($node->expr->name) && $node->class instanceof Node\Name) {
        addFact($c, ['t' => 'vartype', 'var' => $node->expr->name, 'types' => [ltrim($node->class->toString(), '\\')], 'src' => 'instanceof'], $node);
    }
    if ($node instanceof Stmt\Foreach_ && $node->valueVar instanceof Expr\Variable && is_string($node->valueVar->name)) {
        addFact($c, ['t' => 'assign', 'var' => $node->valueVar->name, 'expr' => ['k' => 'elem', 'of' => desc($node->expr, $c)]], $node);
    }
    if ($node instanceof Stmt\Catch_ && $node->var && is_string($node->var->name)) {
        addFact($c, ['t' => 'vartype', 'var' => $node->var->name, 'types' => array_map(fn($t) => ltrim($t->toString(), '\\'), $node->types), 'src' => 'catch'], $node);
    }
    if ($node instanceof Expr\MethodCall || $node instanceof Expr\NullsafeMethodCall) {
        addFact($c, ['t' => 'call', 'kind' => 'method', 'recv' => desc($node->var, $c), 'm' => nameStr($node->name), 'args' => argsDesc($node->args, $c)], $node);
    } elseif ($node instanceof Expr\StaticCall) {
        addFact($c, ['t' => 'call', 'kind' => 'static', 'class' => resolveSpecial(nameStr($node->class), $c), 'm' => nameStr($node->name), 'args' => argsDesc($node->args, $c), 'parentcall' => (nameStr($node->class) === 'parent')], $node);
    } elseif ($node instanceof Expr\FuncCall) {
        addFact($c, ['t' => 'call', 'kind' => 'func', 'n' => nameStr($node->name), 'args' => argsDesc($node->args, $c)], $node);
        if ($node->name instanceof Node\Name && strtolower($node->name->toString()) === 'define' && isset($node->args[0])
            && $node->args[0] instanceof Node\Arg && $node->args[0]->value instanceof Scalar\String_) {
            addFact($c, ['t' => 'gconst', 'n' => ltrim($node->args[0]->value->value, '\\'), 'define' => true], $node);
        }
    } elseif ($node instanceof Expr\New_) {
        $cls = ($node->class instanceof Stmt\Class_) ? null : resolveSpecial(nameStr($node->class), $c);
        addFact($c, ['t' => 'new', 'class' => $cls, 'args' => argsDesc($node->args, $c)], $node);
    } elseif ($node instanceof Expr\PropertyFetch || $node instanceof Expr\NullsafePropertyFetch) {
        addFact($c, ['t' => 'fetch', 'recv' => desc($node->var, $c), 'prop' => nameStr($node->name), 'write' => false,
            'nullsafe' => $node instanceof Expr\NullsafePropertyFetch], $node);
    } elseif ($node instanceof Expr\ArrayDimFetch) {
        addFact($c, ['t' => 'dim', 'of' => desc($node->var, $c), 'key' => $node->dim === null ? null : desc($node->dim, $c)], $node);
    } elseif ($node instanceof Expr\Isset_) {
        foreach ($node->vars as $v) addFact($c, ['t' => 'isset', 'expr' => desc($v, $c)], $node);
    } elseif ($node instanceof Expr\StaticPropertyFetch) {
        addFact($c, ['t' => 'sfetch', 'class' => resolveSpecial(nameStr($node->class), $c), 'prop' => nameStr($node->name)], $node);
    } elseif ($node instanceof Expr\ClassConstFetch) {
        $cls = resolveSpecial(nameStr($node->class), $c);
        if ($cls) addFact($c, ['t' => 'classref', 'class' => $cls, 'const' => nameStr($node->name)], $node);
        elseif ($node->class instanceof Expr && $node->name instanceof Node\Identifier && $node->name->toString() !== 'class') {
            // `$batch::KIND_OPENING`, `$this->kind::X`: the class is an expression; the Python side types it (#READS_CONST)
            addFact($c, ['t' => 'cdyn', 'recv' => desc($node->class, $c), 'const' => $node->name->toString()], $node);
        }
    } elseif ($node instanceof Expr\ConstFetch) {
        // a global constant read (`LIMIT`, `\App\LIMIT`, `use const App\LIMIT`): `ns` is the namespaced candidate PHP tries first
        $cn = $node->name->toString();
        if (!in_array(strtolower($cn), ['true', 'false', 'null'], true) && !str_starts_with($cn, '__')) {
            $nsn = $node->name->getAttribute('namespacedName');
            addFact($c, ['t' => 'constref', 'n' => ltrim($cn, '\\'), 'ns' => $nsn ? $nsn->toString() : null], $node);
        }
    } elseif ($node instanceof Stmt\Const_) {
        foreach ($node->consts as $k) {
            $nsn = $k->namespacedName ?? null;
            addFact($c, ['t' => 'gconst', 'n' => $nsn ? $nsn->toString() : $k->name->toString()], $k);
        }
    } elseif ($node instanceof Stmt\Return_ && $node->expr) {
        addFact($c, ['t' => 'return', 'expr' => desc($node->expr, $c)], $node);
    }

    // closures: params typed become var types; closures get context of enclosing call
    if ($node instanceof Expr\Closure || $node instanceof Expr\ArrowFunction) {
        foreach ($node->params as $p) {
            if ($p->var instanceof Expr\Variable && is_string($p->var->name)) {
                $ts = typeList($p->type);
                if ($ts) addFact($c, ['t' => 'vartype', 'var' => $p->var->name, 'types' => $ts, 'src' => 'closure_param'], $node);
            }
        }
    }

    // push call context for closures passed as arguments (used by migrations, Route groups, Schedule)
    $pushed = false;
    if (($node instanceof Expr\StaticCall || $node instanceof Expr\MethodCall || $node instanceof Expr\FuncCall)) {
        $hasClosure = false; $clo = null;
        foreach ($node->args as $a) { if ($a instanceof Node\Arg && ($a->value instanceof Expr\Closure || $a->value instanceof Expr\ArrowFunction)) { $hasClosure = true; $clo = $a->value; break; } }
        if ($hasClosure) {
            // end: last line of the call (closure bodies of Broadcast::channel / Pest test() / Route groups lie inside)
            // cparams: the closure's parameter names (the first one of a channel callback is the authenticated user)
            $cc = ['m' => nameStr($node->name), 'line' => $node->getStartLine(), 'end' => $node->getEndLine(),
                   'cparams' => array_values(array_map(fn($p) => ($p->var instanceof Expr\Variable && is_string($p->var->name)) ? $p->var->name : '?', $clo->params))];
            if ($node instanceof Expr\StaticCall) $cc['class'] = resolveSpecial(nameStr($node->class), $c);
            $first = $node->args[0] ?? null;
            if ($first instanceof Node\Arg && $first->value instanceof Scalar\String_) $cc['arg0'] = $first->value->value;
            $c->closureStack[] = $cc; $pushed = true;
        }
    }
    foreach ($node->getSubNodeNames() as $sn) {
        walk($node->$sn, $c, $nc);
    }
    if ($pushed) array_pop($c->closureStack);
}

function literal($e) {
    if (!empty($GLOBALS['routeEval'])) { $r = routeLiteral($e); if ($r !== null) return $r; }
    if ($e instanceof Scalar\String_) return $e->value;
    if ($e instanceof Scalar\Int_ || $e instanceof Scalar\Float_) return $e->value;
    if ($e instanceof Expr\ConstFetch) { $n = strtolower($e->name->toString()); return $n === 'true' ? true : ($n === 'false' ? false : null); }
    if ($e instanceof Expr\Array_) {
        $o = [];
        foreach ($e->items as $it) {
            if ($it === null) continue;
            $v = literal($it->value);
            if ($it->key instanceof Scalar\String_) $o[$it->key->value] = $v; else $o[] = $v;
        }
        return $o;
    }
    if ($e instanceof Expr\ClassConstFetch && nameStr($e->name) === 'class') return ['__class__' => ltrim(nameStr($e->class), '\\')];
    return null;
}

function funcLike($fn, Ctx $c, \PhpParser\NameContext $nc, ?string $doc): array {
    $c->facts = []; $c->closureStack = [];
    $params = [];
    $docParams = [];
    if ($doc && preg_match_all('/@param\s+(\S+)\s+\$(\w+)/', $doc, $mm, PREG_SET_ORDER)) {
        foreach ($mm as $m) $docParams[$m[2]] = docTypes($m[1], $nc);
    }
    foreach ($fn->params as $p) {
        $pn = ($p->var instanceof Expr\Variable && is_string($p->var->name)) ? $p->var->name : '?';
        $ts = typeList($p->type);
        if (!$ts && isset($docParams[$pn])) $ts = $docParams[$pn];
        $params[] = ['name' => $pn, 'types' => $ts, 'promoted' => $p->flags !== 0, 'line' => $p->getStartLine()]
            + ($p->default !== null ? ['default' => true] : []) + ($p->variadic ? ['variadic' => true] : []);
    }
    $returns = typeList($fn->returnType ?? null);
    $nullable = ($fn->returnType ?? null) instanceof Node\NullableType
        || (($fn->returnType ?? null) instanceof Node\UnionType && in_array('null', array_map(fn($t) => strtolower((string) $t), $fn->returnType->types), true));
    if ($doc && preg_match('/@return\s+(\S+)/', $doc, $m)) {
        $returns = array_values(array_unique(array_merge($returns, docTypes($m[1], $nc))));
    }
    $templates = docTemplates($doc);
    if (isset($fn->stmts) && $fn->stmts !== null) walk($fn->stmts, $c, $nc);
    if ($fn instanceof Expr\ArrowFunction) walk($fn->expr, $c, $nc);
    $skel = (isset($fn->stmts) && $fn->stmts !== null) ? skelStmts($fn->stmts, $c) : [];
    // a parameter default (`Clock $clock = new SystemClock()`, PHP 8.1) runs on each call that leaves the argument
    // out: its facts come last, marked with the parameter (#212)
    foreach ($fn->params as $p) {
        if ($p->default === null || !($p->var instanceof Expr\Variable) || !is_string($p->var->name)) continue;
        $lo = count($c->facts);
        walk($p->default, $c, $nc);
        for ($i = $lo; $i < count($c->facts); $i++) $c->facts[$i]['default_arg'] = $p->var->name;
    }
    // `#[Attr(Foo::BAR)]` on the function-like: constant reads, marked `attr`
    if (!empty($fn->attrGroups)) {
        $lo = count($c->facts);
        walk($fn->attrGroups, $c, $nc);
        for ($i = $lo; $i < count($c->facts); $i++) $c->facts[$i]['attr'] = true;
    }
    return ['params' => $params, 'returns' => $returns, 'returns_nullable' => $nullable, 'facts' => $c->facts, 'skel' => $skel,
            'templates' => $templates];
}

function classLike(Stmt\ClassLike $cl, Ctx $c, \PhpParser\NameContext $nc, string $rel): array {
    $kind = $cl instanceof Stmt\Interface_ ? 'interface' : ($cl instanceof Stmt\Trait_ ? 'trait' : ($cl instanceof Stmt\Enum_ ? 'enum' : 'class'));
    $fq = isset($cl->namespacedName) && $cl->namespacedName ? $cl->namespacedName->toString() : ('class@anonymous:' . $rel . ':' . $cl->getStartLine());
    $c->class = $fq;
    $extends = [];
    if ($cl instanceof Stmt\Class_ && $cl->extends) $extends = [ltrim($cl->extends->toString(), '\\')];
    if ($cl instanceof Stmt\Interface_) $extends = array_map(fn($n) => ltrim($n->toString(), '\\'), $cl->extends);
    $c->parent = $extends[0] ?? null;
    $impl = ($cl instanceof Stmt\Class_ || $cl instanceof Stmt\Enum_) ? array_map(fn($n) => ltrim($n->toString(), '\\'), $cl->implements) : [];
    $traits = []; $props = []; $methods = []; $consts = []; $cases = [];
    $cdoc = docText($cl);
    $docProps = [];
    if ($cdoc && preg_match_all('/@property(?:-read|-write)?\s+(\S+)\s+\$(\w+)/', $cdoc, $mm, PREG_SET_ORDER)) {
        foreach ($mm as $m) $docProps[] = ['name' => $m[2], 'types' => docTypes($m[1], $nc), 'src' => 'doc'];
    }
    // class-level constant reads: property defaults, constant values, enum case values, attribute arguments
    $cc = new Ctx(); $cc->class = $fq; $cc->parent = $c->parent;
    walk($cl->attrGroups, $cc, $nc);
    foreach ($cl->stmts as $s) {
        if ($s instanceof Stmt\Property) { walk($s->attrGroups, $cc, $nc); foreach ($s->props as $p) if ($p->default) walk($p->default, $cc, $nc); }
        elseif ($s instanceof Stmt\ClassConst) { walk($s->attrGroups, $cc, $nc); foreach ($s->consts as $k) walk($k->value, $cc, $nc); }
        elseif ($s instanceof Stmt\EnumCase) { walk($s->attrGroups, $cc, $nc); if ($s->expr) walk($s->expr, $cc, $nc); }
    }
    foreach ($cl->stmts as $s) {
        if ($s instanceof Stmt\TraitUse) {
            foreach ($s->traits as $t) $traits[] = ltrim($t->toString(), '\\');
        } elseif ($s instanceof Stmt\Property) {
            $pd = docText($s);
            $ts = typeList($s->type);
            if (!$ts && $pd && preg_match('/@var\s+(\S+)/', $pd, $m)) $ts = docTypes($m[1], $nc);
            foreach ($s->props as $p) {
                $props[] = ['name' => $p->name->toString(), 'types' => $ts, 'static' => $s->isStatic(), 'default' => $p->default ? literal($p->default) : null,
                    'line' => $s->getStartLine(), 'doc' => $pd];
            }
        } elseif ($s instanceof Stmt\EnumCase) {
            $cases[] = ['name' => $s->name->toString(), 'line' => $s->getStartLine()];
        } elseif ($s instanceof Stmt\ClassConst) {
            foreach ($s->consts as $k) $consts[] = ['name' => $k->name->toString(), 'value' => literal($k->value), 'line' => $s->getStartLine()];
        } elseif ($s instanceof Stmt\ClassMethod) {
            $md = docText($s);
            $f = funcLike($s, $c, $nc, $md);
            if ($s->name->toString() === '__construct') {
                foreach ($f['params'] as $p) if ($p['promoted']) $props[] = ['name' => $p['name'], 'types' => $p['types'], 'static' => false, 'default' => null, 'line' => $p['line'], 'doc' => null, 'promoted' => true];
            }
            $attrArgs = attrArgs($s->attrGroups);
            $methods[] = ['name' => $s->name->toString(), 'static' => $s->isStatic(), 'abstract' => $s->isAbstract() || $cl instanceof Stmt\Interface_,
                'attributes' => array_map(fn($a) => $a['name'], $attrArgs), 'attribute_args' => $attrArgs,
                'visibility' => $s->isPublic() ? 'public' : ($s->isProtected() ? 'protected' : 'private'),
                'line' => $s->getStartLine(), 'end_line' => $s->getEndLine(), 'doc' => $md] + $f;
        }
    }
    foreach ($docProps as $dp) $props[] = $dp + ['static' => false, 'default' => null, 'line' => $cl->getStartLine(), 'doc' => null];
    $abstract = $cl instanceof Stmt\Class_ ? $cl->isAbstract() : false;
    return ['kind' => $kind, 'fqcn' => $fq, 'extends' => $extends, 'implements' => $impl, 'traits' => $traits, 'abstract' => $abstract,
        'line' => $cl->getStartLine(), 'end_line' => $cl->getEndLine(), 'doc' => $cdoc, 'props' => $props, 'consts' => $consts, 'cases' => $cases,
        'cfacts' => $cc->facts, 'attributes' => attrArgs($cl->attrGroups), 'methods' => $methods,
        'templates' => docTemplates($cdoc)];
}

/** PHP 8 attributes with literal arguments (route attributes, and any other attribute the framework layer reads). */
function attrArgs(array $groups): array {
    $out = [];
    foreach ($groups as $ag) {
        foreach ($ag->attrs as $at) {
            $args = [];
            $named = new \stdClass();
            foreach ($at->args as $arg) {
                $v = literal($arg->value);
                if ($arg->name !== null) $named->{$arg->name->toString()} = $v;
                else $args[] = $v;
            }
            $out[] = ['name' => ltrim($at->name->toString(), '\\'), 'args' => $args, 'named' => $named, 'line' => $at->getStartLine()];
        }
    }
    return $out;
}

/** Collect class-likes anywhere in the tree (incl. anonymous classes in `return new class ...`). */
class Collector extends \PhpParser\NodeVisitorAbstract {
    public array $classes = []; public array $functions = [];
    public function __construct(public string $rel, public \PhpParser\NameContext $nc) {}
    public function enterNode(Node $n) {
        if ($n instanceof Stmt\ClassLike) { $this->classes[] = $n; }
        if ($n instanceof Stmt\Function_) { $this->functions[] = $n; }
        if ($n instanceof Expr\New_ && $n->class instanceof Stmt\Class_) { $this->classes[] = $n->class; }
        return null;
    }
}

$out = fopen('php://stdout', 'w');
foreach ($files as $rel) {
    $path = $root . '/' . $rel;
    $code = @file_get_contents($path);
    if ($code === false) continue;
    $GLOBALS['branchyMemo'] = [];
    $rec = ['file' => $rel, 'classes' => [], 'functions' => [], 'top' => null, 'error' => null, 'namespace' => null, 'uses' => []];
    try {
        $ast = $parser->parse($code);
        $nr = new NameResolver(null, ['preserveOriginalNames' => true, 'replaceNodes' => true]);
        $tr = new NodeTraverser(); $tr->addVisitor($nr);
        $ast = $tr->traverse($ast);
        $nc = $nr->getNameContext();
        foreach ($ast as $st) {
            if ($st instanceof Stmt\Namespace_) { $rec['namespace'] = $st->name ? $st->name->toString() : null; }
        }
        $col = new Collector($rel, $nc);
        $t2 = new NodeTraverser(); $t2->addVisitor($col); $t2->traverse($ast);
        foreach ($col->classes as $cl) {
            $c = new Ctx();
            $rec['classes'][] = classLike($cl, $c, $nc, $rel);
        }
        foreach ($col->functions as $fn) {
            $c = new Ctx();
            $f = funcLike($fn, $c, $nc, docText($fn));
            $rec['functions'][] = ['name' => $fn->namespacedName ? $fn->namespacedName->toString() : $fn->name->toString(), 'line' => $fn->getStartLine(), 'end_line' => $fn->getEndLine(), 'doc' => docText($fn)] + $f;
        }
        // top-level (file scope) code: routes, config, console schedules, migrations' `return new class`
        $c = new Ctx();
        $top = [];
        foreach ($ast as $st) {
            $stmts = $st instanceof Stmt\Namespace_ ? $st->stmts : [$st];
            foreach ($stmts as $s) {
                if ($s instanceof Stmt\ClassLike || $s instanceof Stmt\Function_ || $s instanceof Stmt\Use_ || $s instanceof Stmt\GroupUse) continue;
                $top[] = $s;
            }
        }
        $c->facts = [];
        walk($top, $c, $nc);
        $rec['top'] = $c->facts;
        // config files: literal structure of `return [...]` with env() calls
        if (str_starts_with($rel, 'config/')) {
            foreach ($top as $s) if ($s instanceof Stmt\Return_ && $s->expr instanceof Expr\Array_) $rec['config'] = configTree($s->expr, $c);
        }
        if (preg_match('#^routes/#', $rel)) {
            $GLOBALS['routeEval'] = true; $GLOBALS['routeVars'] = [];
            try {
                $rec['routes'] = routeWalk($top, ['prefix' => '', 'middleware' => [], 'name' => '', 'controller' => null], $c);
            } finally { $GLOBALS['routeEval'] = false; $GLOBALS['routeVars'] = []; }
            if ($c->routeLoops) $rec['route_loops'] = $c->routeLoops;
        }
        if (preg_match('#^(bootstrap/|app/Providers/)#', $rel) || str_contains($rel, 'RouteServiceProvider')) {
            $mounts = routeMounts($ast);
            if ($mounts) $rec['route_mounts'] = $mounts;
        }
    } catch (\Throwable $e) {
        $rec['error'] = get_class($e) . ': ' . $e->getMessage();
    }
    fwrite($out, json_encode($rec, JSON_UNESCAPED_SLASHES | JSON_INVALID_UTF8_SUBSTITUTE | JSON_PARTIAL_OUTPUT_ON_ERROR) . "\n");
}

/** config/*.php: walk returned array; leaves carry env() reads and literal defaults. */
function configTree(Expr\Array_ $a, Ctx $c, string $prefix = ''): array {
    $out = [];
    foreach ($a->items as $it) {
        if ($it === null || !($it->key instanceof Scalar\String_)) continue;
        $key = ($prefix === '' ? '' : $prefix . '.') . $it->key->value;
        $node = ['key' => $key, 'line' => $it->getStartLine(), 'envs' => [], 'literal' => null, 'children' => []];
        $v = $it->value;
        if ($v instanceof Expr\Array_) {
            $node['children'] = configTree($v, $c, $key);
        }
        // collect env() calls in the value (not in nested arrays' children which are handled recursively)
        $finder = new \PhpParser\NodeFinder();
        $calls = ($v instanceof Expr\Array_) ? [] : $finder->find($v, fn($n) => $n instanceof Expr\FuncCall && $n->name instanceof Node\Name && $n->name->toString() === 'env');
        foreach ($calls as $call) {
            $arg0 = $call->args[0] ?? null; $arg1 = $call->args[1] ?? null;
            if ($arg0 instanceof Node\Arg && $arg0->value instanceof Scalar\String_) {
                $node['envs'][] = ['env' => $arg0->value->value, 'default' => ($arg1 instanceof Node\Arg) ? literal($arg1->value) : null, 'line' => $call->getStartLine()];
            }
        }
        if (!($v instanceof Expr\Array_)) {
            $node['literal'] = literal($v);
            if ($node['literal'] === null && $calls && count($calls) === 1) {
                $d = $node['envs'][0]['default'] ?? null; if (is_string($d)) $node['default_literal'] = $d;
            }
            $cfg = $finder->find($v, fn($n) => $n instanceof Expr\FuncCall && $n->name instanceof Node\Name && $n->name->toString() === 'config');
            foreach ($cfg as $call) {
                $a0 = $call->args[0] ?? null;
                if ($a0 instanceof Node\Arg && $a0->value instanceof Scalar\String_) $node['config_refs'][] = $a0->value->value;
            }
        }
        $out[] = $node;
    }
    return $out;
}

/** English singular, in the order Laravel's `Str::singular` (Doctrine inflector) applies it:
 *  irregular whole word, then uninflected, then the first matching transformation. */
function laravelSingular(string $word): string {
    static $irregular = [
        'children' => 'child', 'men' => 'man', 'women' => 'woman', 'people' => 'person',
        'mice' => 'mouse', 'geese' => 'goose', 'feet' => 'foot', 'teeth' => 'tooth',
        'criteria' => 'criterion', 'phenomena' => 'phenomenon', 'alumni' => 'alumnus',
        'leaves' => 'leaf', 'knives' => 'knife', 'lives' => 'life', 'wives' => 'wife',
        'selves' => 'self', 'shelves' => 'shelf', 'halves' => 'half', 'loaves' => 'loaf',
        'octopi' => 'octopus', 'person' => 'person',
    ];
    $lower = strtolower($word);
    if (isset($irregular[$lower])) return $irregular[$lower];
    static $uninflected = '/^(?:.*media|.*ss|advice|aircraft|art|baggage|bison|blood|butter|cattle|chassis|clippers|clothing|cod|compression|corps|data|debris|diabetes|equipment|feedback|fish|flour|furniture|gold|hardware|hovercraft|information|jeans|knowledge|luggage|money|moose|news|offspring|pants|plankton|police|rice|series|sheep|species|staff|sugar|swine|talent|traffic|travel|trousers|tuna|wheat|wisdom|status|clothes)$/i';
    if (preg_match($uninflected, $word)) return $word;
    static $rules = [
        '/(s)tatuses$/i' => '$1tatus',
        '/(quiz)zes$/i' => '$1',
        '/(matr)ices$/i' => '$1ix',
        '/(vert|ind)ices$/i' => '$1ex',
        '/^(ox)en/i' => '$1',
        '/(alias)(es)*$/i' => '$1',
        '/(octop|vir)(us|i)$/i' => '$1us',
        '/(cris|ax|test)es$/i' => '$1is',
        '/(shoe)s$/i' => '$1',
        '/(o)es$/i' => '$1',
        '/(bus)(es)*$/i' => '$1',
        '/(x|ch|ss|sh)es$/i' => '$1',
        '/(m)ovies$/i' => '$1ovie',
        '/(s)eries$/i' => '$1eries',
        '/([^aeiouy]|qu)ies$/i' => '$1y',
        '/([lr])ves$/i' => '$1f',
        '/(tive)s$/i' => '$1',
        '/(hive)s$/i' => '$1',
        '/([^f])ves$/i' => '$1fe',
        '/(^analy)ses$/i' => '$1sis',
        '/((a)naly|(b)a|(d)iagno|(p)arenthe|(p)rogno|(s)ynop|(t)he)ses$/i' => '$1$2sis',
        '/([ti])a$/i' => '$1um',
        '/(n)ews$/i' => '$1ews',
        '/(ss)$/i' => '$1',
        '/s$/i' => '',
    ];
    foreach ($rules as $pattern => $replacement) {
        $next = preg_replace($pattern, $replacement, $word, 1, $count);
        if ($count) return $next;
    }
    return $word;
}

/** `ResourceRegistrar::getResourceWildcard`: explicit `parameters()`, otherwise singular, then `-` → `_`. */
function resourceWildcard(string $segment, array $parameters): string {
    if (isset($parameters[$segment]) && is_string($parameters[$segment]) && $parameters[$segment] !== '') {
        $value = $parameters[$segment];
    } else {
        $value = laravelSingular($segment);
    }
    return str_replace('-', '_', $value);
}

/** Base URI (`getResourceUri`): dotted names expand, then the last `{param}` is stripped for the collection path. */
function resourceBaseUri(string $name, array $parameters): string {
    if (!str_contains($name, '.')) return $name;
    $segments = explode('.', $name);
    $parts = [];
    foreach ($segments as $segment) {
        $parts[] = $segment . '/{' . resourceWildcard($segment, $parameters) . '}';
    }
    $uri = implode('/', $parts);
    $last = resourceWildcard((string) end($segments), $parameters);
    return str_replace('/{' . $last . '}', '', $uri);
}

function resourceRouteName(string $resourceName, string $method, $names, string $as): string {
    if (is_array($names) && isset($names[$method]) && is_string($names[$method])) return $names[$method];
    $name = is_string($names) ? $names : $resourceName;
    $prefix = $as !== '' ? $as . '.' : '';
    return $prefix . $name . '.' . $method;
}

function resourceApplyOptions(array &$resource, array $opts): void {
    if (isset($opts['only'])) $resource['only'] = array_values(array_filter((array) $opts['only'], 'is_string'));
    if (isset($opts['except'])) $resource['except'] = array_values(array_filter((array) $opts['except'], 'is_string'));
    if (isset($opts['parameters']) && is_array($opts['parameters'])) {
        $resource['parameters'] = array_filter($opts['parameters'], 'is_string');
    }
    if (array_key_exists('shallow', $opts)) $resource['shallow'] = (bool) $opts['shallow'];
    if (array_key_exists('names', $opts)) $resource['names'] = $opts['names'];
    if (isset($opts['as']) && is_string($opts['as'])) $resource['as'] = $opts['as'];
    $fields = $opts['bindingFields'] ?? ($opts['scoped'] ?? null);
    if (is_array($fields)) {
        $resource['scoped'] = true;
        $resource['binding_fields'] = array_filter($fields, fn($v) => is_string($v) || $v === null);
    }
}

function resourceRegistration(bool $api, array $items, int $line, array $opts): array {
    $resource = [
        'line' => $line, 'api' => $api, 'items' => $items, 'only' => null, 'except' => null,
        'parameters' => [], 'shallow' => false, 'names' => null, 'as' => '', 'scoped' => false, 'binding_fields' => [],
    ];
    if ($api) {
        $only = ['index', 'show', 'store', 'update', 'destroy'];
        if (isset($opts['except'])) $only = array_values(array_diff($only, array_filter((array) $opts['except'], 'is_string')));
        $opts = array_merge(['only' => $only], $opts);
    }
    resourceApplyOptions($resource, $opts);
    return $resource;
}

function resourceItemsFromCall(string $lm, array $args): array {
    if ($lm === 'apiresources' || $lm === 'resources') {
        $arg = $args[0] ?? null;
        $value = $arg instanceof Node\Arg ? $arg->value : null;
        if (!($value instanceof Expr\Array_)) return [];
        $items = [];
        foreach ($value->items as $item) {
            if ($item === null || $item->key === null) continue;
            $name = literal($item->key);
            if (!is_string($name)) continue;
            $items[] = ['name' => $name, 'class' => strList($item->value)[0] ?? null];
        }
        return $items;
    }
    return [['name' => strList($args[0] ?? null)[0] ?? '?', 'class' => strList($args[1] ?? null)[0] ?? null]];
}

function expandResource(array $resource, array $local, array $localMw): array {
    $defaults = ['index', 'create', 'store', 'show', 'edit', 'update', 'destroy'];
    $methods = $defaults;
    if ($resource['only']) $methods = array_values(array_intersect($methods, $resource['only']));
    if ($resource['except']) $methods = array_values(array_diff($methods, $resource['except']));
    $member = ['show' => true, 'edit' => true, 'update' => true, 'destroy' => true];
    $verbs = ['index' => 'GET', 'create' => 'GET', 'store' => 'POST', 'show' => 'GET', 'edit' => 'GET', 'update' => 'PUT', 'destroy' => 'DELETE'];
    $routes = [];
    $parameters = $resource['parameters'];
    foreach ($resource['items'] as $item) {
        $raw = trim((string) $item['name'], '/');
        $extra = '';
        if (str_contains($raw, '/')) {
            $segments = explode('/', $raw);
            $extra = implode('/', array_slice($segments, 0, -1));
            $raw = (string) end($segments);
        }
        $segments = $raw === '' ? [] : explode('.', $raw);
        $last = $segments ? (string) end($segments) : $raw;
        $base = resourceWildcard($last, $parameters);
        foreach ($methods as $action) {
            $uriName = ($resource['shallow'] && isset($member[$action])) ? $last : $raw;
            $path = resourceBaseUri($uriName, $parameters);
            if ($action === 'create') $path .= '/create';
            elseif ($action === 'edit') $path .= '/{' . $base . '}/edit';
            elseif (isset($member[$action])) $path .= '/{' . $base . '}';
            $path = trim($extra . '/' . $path, '/');
            $row = [
                'methods' => [$verbs[$action]], 'uri' => $path,
                'action' => ['class' => $item['class'], 'method' => $action], 'line' => $resource['line'],
                'prefix' => $local['prefix'],
                'full_uri' => '/' . trim($local['prefix'] . '/' . $path, '/'),
                'middleware' => array_values(array_unique(array_merge($local['middleware'], $localMw))),
                'name' => $local['name'] . resourceRouteName($uriName, $action, $resource['names'], $resource['as']),
                'resource' => true,
            ];
            if ($resource['scoped']) {
                $row['scoped'] = true;
                if ($resource['binding_fields']) $row['binding_fields'] = $resource['binding_fields'];
            }
            $routes[] = $row;
        }
    }
    return $routes;
}

/** routes/*.php: Route facade chains with group context (prefix/middleware/name/controller). */
function routeChain(Expr $e): ?array {
    // returns list of [name, args, line] from root Route:: static call outward
    $chain = [];
    while ($e instanceof Expr\MethodCall) { array_unshift($chain, [nameStr($e->name), $e->args, $e->getStartLine()]); $e = $e->var; }
    if ($e instanceof Expr\StaticCall && nameStr($e->class) !== null && preg_match('/(^|\\\\)Route$/', nameStr($e->class))) {
        array_unshift($chain, [nameStr($e->name), $e->args, $e->getStartLine()]);
        return $chain;
    }
    return null;
}
function strList($e): array {
    if ($e instanceof Node\Arg) $e = $e->value;
    $l = literal($e);
    if (is_string($l)) return [$l];
    if (is_array($l)) return array_values(array_filter(array_map(fn($x) => is_string($x) ? $x : (is_array($x) && isset($x['__class__']) ? $x['__class__'] : null), $l)));
    if ($e instanceof Expr\ClassConstFetch) return [ltrim(nameStr($e->class), '\\')];
    return [];
}
/* ---------------- #184: routes registered in loops over literal data ----------------
 * While a route file is walked, $GLOBALS['routeEval'] is on and $GLOBALS['routeVars'] holds the loop variables (and
 * plain `$x = [...]` assignments) in scope, so literal() also evaluates variables, interpolated strings, `.`
 * concatenation, class constants and enum cases (`Genre::cases()`, `$g->value`).
 */

/** A class-like declared in the project (enum cases, class constants), found by its file's short name. */
function projectClassLike(string $fqcn): ?Stmt\ClassLike {
    $cache = &$GLOBALS['classLikeCache'];
    if (array_key_exists($fqcn, $cache)) return $cache[$fqcn];
    $cache[$fqcn] = null;
    $short = substr(strrchr('\\' . $fqcn, '\\'), 1);
    foreach ($GLOBALS['files'] as $rel) {
        if (basename($rel) !== $short . '.php') continue;
        $code = @file_get_contents($GLOBALS['root'] . '/' . $rel);
        if ($code === false) continue;
        try {
            $ast = $GLOBALS['parser']->parse($code);
            $tr = new NodeTraverser(); $tr->addVisitor(new NameResolver()); $ast = $tr->traverse($ast);
        } catch (\Throwable $e) { continue; }
        foreach ((new \PhpParser\NodeFinder())->findInstanceOf($ast, Stmt\ClassLike::class) as $cl) {
            if ($cl->namespacedName && $cl->namespacedName->toString() === $fqcn) { $cache[$fqcn] = $cl; return $cl; }
        }
    }
    return null;
}

/** Enum cases as ['__enum__' => FQCN, 'name' => ..., 'value' => ...]; null when the enum is not in the project. */
function enumCases(string $fqcn): ?array {
    $cl = projectClassLike($fqcn);
    if (!($cl instanceof Stmt\Enum_)) return null;
    $out = [];
    foreach ($cl->stmts as $s) {
        if ($s instanceof Stmt\EnumCase) {
            $out[] = ['__enum__' => $fqcn, 'name' => $s->name->toString(), 'value' => $s->expr ? literal($s->expr) : null];
        }
    }
    return $out;
}

function classConstValue(string $fqcn, string $name) {
    $cl = projectClassLike($fqcn);
    if (!$cl) return null;
    foreach ($cl->stmts as $s) {
        if ($s instanceof Stmt\ClassConst) foreach ($s->consts as $k) if ($k->name->toString() === $name) return literal($k->value);
        if ($s instanceof Stmt\EnumCase && $s->name->toString() === $name)
            return ['__enum__' => $fqcn, 'name' => $name, 'value' => $s->expr ? literal($s->expr) : null];
    }
    return null;
}

/** Route-file evaluation beyond plain literals; null when the expression is not one of these forms. */
function routeLiteral($e) {
    if ($e instanceof Expr\Variable && is_string($e->name)) {
        $vars = $GLOBALS['routeVars'];
        return array_key_exists($e->name, $vars) ? $vars[$e->name] : null;
    }
    if ($e instanceof Scalar\InterpolatedString) {
        $out = '';
        foreach ($e->parts as $p) {
            if ($p instanceof Node\InterpolatedStringPart) { $out .= $p->value; continue; }
            $v = literal($p);
            if (!is_string($v) && !is_int($v)) return null;
            $out .= (string) $v;
        }
        return $out;
    }
    if ($e instanceof Expr\BinaryOp\Concat) {
        $l = literal($e->left); $r = literal($e->right);
        if ((is_string($l) || is_int($l)) && (is_string($r) || is_int($r))) return $l . $r;
        return null;
    }
    if ($e instanceof Expr\PropertyFetch && $e->name instanceof Node\Identifier) {
        $of = literal($e->var);
        $n = $e->name->toString();
        if (is_array($of) && isset($of['__enum__']) && ($n === 'value' || $n === 'name')) return $of[$n];
        return null;
    }
    if ($e instanceof Expr\ClassConstFetch && $e->name instanceof Node\Identifier && $e->name->toString() !== 'class'
        && $e->class instanceof Node\Name) {
        return classConstValue(ltrim($e->class->toString(), '\\'), $e->name->toString());
    }
    if ($e instanceof Expr\StaticCall && $e->class instanceof Node\Name && nameStr($e->name) === 'cases' && !$e->args) {
        return enumCases(ltrim($e->class->toString(), '\\'));
    }
    if ($e instanceof Expr\ArrayDimFetch && $e->dim !== null) {
        $of = literal($e->var); $k = literal($e->dim);
        if (is_array($of) && !isset($of['__class__']) && !isset($of['__enum__']) && (is_string($k) || is_int($k))) return $of[$k] ?? null;
        return null;
    }
    if ($e instanceof Expr\BinaryOp\Coalesce) {
        // only `$map[$key] ?? default` over a literal map: a missing key takes the default
        $l = $e->left;
        if (!($l instanceof Expr\ArrayDimFetch) || $l->dim === null || !is_array(literal($l->var))) return null;
        $v = literal($l);
        return $v !== null ? $v : literal($e->right);
    }
    if ($e instanceof Expr\StaticCall && $e->class instanceof Node\Name && preg_match('/(^|\\\\)Arr$/', $e->class->toString())
        && nameStr($e->name) === 'wrap' && count($e->args) === 1 && $e->args[0] instanceof Node\Arg) {
        $v = literal($e->args[0]->value);
        if ($v === null) {
            $raw = $e->args[0]->value;
            // Arr::wrap($map[$key] ?? []) with the key missing: the default
            return ($raw instanceof Expr\BinaryOp\Coalesce) ? [] : null;
        }
        return is_array($v) && !isset($v['__class__']) && !isset($v['__enum__']) ? $v : [$v];
    }
    if ($e instanceof Expr\FuncCall && $e->name instanceof Node\Name && in_array(strtolower($e->name->toString()), ['array_keys', 'array_values'], true)
        && count($e->args) === 1 && $e->args[0] instanceof Node\Arg) {
        $a = literal($e->args[0]->value);
        if (!is_array($a)) return null;
        return strtolower($e->name->toString()) === 'array_keys' ? array_keys($a) : array_values($a);
    }
    return null;
}

/** Does the subtree register a route through the Route facade? */
function hasRouteCall($nodes): bool {
    $f = new \PhpParser\NodeFinder();
    return (bool) $f->findFirst(is_array($nodes) ? $nodes : [$nodes], fn($n) => $n instanceof Expr\StaticCall
        && nameStr($n->class) !== null && preg_match('/(^|\\\\)Route$/', nameStr($n->class)));
}

function paramName($p): ?string {
    return ($p->var instanceof Expr\Variable && is_string($p->var->name)) ? $p->var->name : null;
}

function callbackBody($fn): array {
    if ($fn instanceof Expr\ArrowFunction) return [new Stmt\Expression($fn->expr, $fn->getAttributes())];
    return $fn->stmts;
}

/** A loop statement around Route:: calls: [iterable expr, key var, value var, body stmts], or null. */
function routeLoopOf(Stmt $s): ?array {
    if ($s instanceof Stmt\Foreach_) {
        if (!hasRouteCall($s->stmts)) return null;
        $k = ($s->keyVar instanceof Expr\Variable && is_string($s->keyVar->name)) ? $s->keyVar->name : null;
        $v = ($s->valueVar instanceof Expr\Variable && is_string($s->valueVar->name)) ? $s->valueVar->name : false;
        return [$s->expr, $k, $v, $s->stmts];
    }
    if ($s instanceof Stmt\For_ || $s instanceof Stmt\While_ || $s instanceof Stmt\Do_) {
        return hasRouteCall($s->stmts) ? [null, null, false, $s->stmts] : null;
    }
    if (!($s instanceof Stmt\Expression)) return null;
    $e = $s->expr;
    $isFn = fn($a) => $a instanceof Node\Arg && ($a->value instanceof Expr\Closure || $a->value instanceof Expr\ArrowFunction);
    // collect([...])->each(fn ($v, $k) => ...) / ->map(...)
    if ($e instanceof Expr\MethodCall && in_array(strtolower((string) nameStr($e->name)), ['each', 'map'], true)
        && $isFn($e->args[0] ?? null)) {
        $fn = $e->args[0]->value;
        if (!hasRouteCall(callbackBody($fn))) return null;
        $src = $e->var;
        $iter = null;
        if ($src instanceof Expr\FuncCall && nameStr($src->name) === 'collect' && ($src->args[0] ?? null) instanceof Node\Arg) $iter = $src->args[0]->value;
        elseif ($src instanceof Expr\StaticCall && nameStr($src->name) === 'make' && ($src->args[0] ?? null) instanceof Node\Arg
            && preg_match('/(^|\\\\)Collection$/', (string) nameStr($src->class))) $iter = $src->args[0]->value;
        return [$iter, isset($fn->params[1]) ? paramName($fn->params[1]) : null, isset($fn->params[0]) ? (paramName($fn->params[0]) ?? false) : null, callbackBody($fn)];
    }
    if ($e instanceof Expr\FuncCall && $e->name instanceof Node\Name) {
        $n = strtolower($e->name->toString());
        // array_map(fn ($v) => ..., [...]) / array_walk([...], fn ($v, $k) => ...)
        if ($n === 'array_map' && $isFn($e->args[0] ?? null) && ($e->args[1] ?? null) instanceof Node\Arg) {
            $fn = $e->args[0]->value;
            if (!hasRouteCall(callbackBody($fn))) return null;
            return [$e->args[1]->value, null, isset($fn->params[0]) ? (paramName($fn->params[0]) ?? false) : null, callbackBody($fn)];
        }
        if ($n === 'array_walk' && $isFn($e->args[1] ?? null) && ($e->args[0] ?? null) instanceof Node\Arg) {
            $fn = $e->args[1]->value;
            if (!hasRouteCall(callbackBody($fn))) return null;
            return [$e->args[0]->value, isset($fn->params[1]) ? paramName($fn->params[1]) : null, isset($fn->params[0]) ? (paramName($fn->params[0]) ?? false) : null, callbackBody($fn)];
        }
    }
    return null;
}

function bindingScalar($v) {
    if (is_array($v) && isset($v['__enum__'])) return $v['__enum__'] . '::' . $v['name'];
    if (is_array($v) && isset($v['__class__'])) return $v['__class__'];
    return $v;
}

/** Unroll one route loop; returns its routes (null routes when it is not unrolled: a blind spot with a reason). */
function unrollRouteLoop(Stmt $s, array $loop, array $ctx, Ctx $c): array {
    [$iterExpr, $kv, $vv, $body] = $loop;
    $rec = ['line' => $s->getStartLine(), 'end' => $s->getEndLine(), 'unrolled' => false, 'reason' => null];
    $items = $iterExpr === null ? null : literal($iterExpr);
    $combos = ($ctx['combos'] ?? 1);
    if ($iterExpr === null) $rec['reason'] = 'loop is not over a literal list';
    elseif (!is_array($items)) $rec['reason'] = 'iterable not literal';
    elseif ($vv === false) $rec['reason'] = 'loop variable is destructured';
    elseif (count($items) * $combos > ROUTE_LOOP_MAX) $rec['reason'] = 'more than ' . ROUTE_LOOP_MAX . ' combinations';
    if ($rec['reason'] !== null) { $c->routeLoops[] = $rec; return []; }
    $rec['unrolled'] = true;
    $idx = count($c->routeLoops);
    $c->routeLoops[] = $rec;
    $routes = [];
    $saved = $GLOBALS['routeVars'];
    $inner = $ctx; $inner['combos'] = $combos * max(1, count($items));
    foreach ($items as $k => $v) {
        $binding = [];
        if ($kv !== null) { $GLOBALS['routeVars'][$kv] = $k; $binding[$kv] = bindingScalar($k); }
        if ($vv !== null) { $GLOBALS['routeVars'][$vv] = $v; $binding[$vv] = bindingScalar($v); }
        foreach (routeWalk($body, $inner, $c) as $r) {
            if (isset($r['unrolled_from'])) $r['unrolled_from']['binding'] = $binding + $r['unrolled_from']['binding'];
            else $r['unrolled_from'] = ['line' => $rec['line'], 'end' => $rec['end'], 'binding' => $binding];
            $routes[] = $r;
        }
        $GLOBALS['routeVars'] = $saved;
    }
    $c->routeLoops[$idx]['routes'] = count($routes);
    return $routes;
}

/* ---------------- #191: where route files are mounted (bootstrap/app.php, RouteServiceProvider) ---------------- */
function routeFileIn($e): ?string {
    if ($e === null) return null;
    foreach ((new \PhpParser\NodeFinder())->findInstanceOf([$e], Scalar\String_::class) as $s) {
        if (preg_match('#(?:^|/)(routes/[\w./-]+\.php)$#', $s->value, $m)) return $m[1];
    }
    return null;
}

/** [{file: routes/x.php, prefix, line, how}] from withRouting(api:, apiPrefix:, web:, then:) and
 *  Route::prefix(...)->group(base_path('routes/x.php')) calls anywhere in the file. */
function routeMounts(array $ast): array {
    $out = [];
    $finder = new \PhpParser\NodeFinder();
    foreach ($finder->findInstanceOf($ast, Expr\MethodCall::class) as $mc) {
        $n = strtolower((string) nameStr($mc->name));
        if ($n === 'withrouting') {
            $named = [];
            foreach ($mc->args as $a) if ($a instanceof Node\Arg && $a->name) $named[$a->name->toString()] = $a->value;
            $prefix = isset($named['apiPrefix']) ? literal($named['apiPrefix']) : 'api';
            if (!is_string($prefix)) continue;
            foreach (['api' => trim($prefix, '/'), 'web' => ''] as $key => $p) {
                if (!isset($named[$key])) continue;
                $vals = $named[$key] instanceof Expr\Array_ ? array_map(fn($it) => $it ? $it->value : null, $named[$key]->items) : [$named[$key]];
                foreach ($vals as $v) {
                    $f = routeFileIn($v);
                    if ($f) $out[] = ['file' => $f, 'prefix' => $p, 'line' => $mc->getStartLine(), 'how' => $key === 'api' ? 'withRouting(apiPrefix)' : 'withRouting(web)'];
                }
            }
            continue;
        }
        if ($n !== 'group') continue;
        $arg = null; $prefix = '';
        if (count($mc->args) === 1 && $mc->args[0] instanceof Node\Arg && !($mc->args[0]->value instanceof Expr\Closure)) $arg = $mc->args[0]->value;
        if (!$arg) continue;
        $f = routeFileIn($arg);
        if (!$f) continue;
        $e = $mc->var;
        $parts = [];
        while ($e instanceof Expr\MethodCall || $e instanceof Expr\StaticCall) {
            if (strtolower((string) nameStr($e->name)) === 'prefix') {
                $p = strList($e->args[0] ?? null)[0] ?? '';
                array_unshift($parts, trim($p, '/'));
            }
            if ($e instanceof Expr\StaticCall) break;
            $e = $e->var;
        }
        $out[] = ['file' => $f, 'prefix' => trim(implode('/', array_filter($parts, fn($x) => $x !== '')), '/'), 'line' => $mc->getStartLine(), 'how' => 'group'];
    }
    // Route::group(['prefix' => 'api'], base_path('routes/api.php'))
    foreach ($finder->findInstanceOf($ast, Expr\StaticCall::class) as $sc) {
        if (strtolower((string) nameStr($sc->name)) !== 'group' || count($sc->args) !== 2) continue;
        $a0 = $sc->args[0]; $a1 = $sc->args[1];
        if (!($a0 instanceof Node\Arg) || !($a0->value instanceof Expr\Array_) || !($a1 instanceof Node\Arg)) continue;
        $f = routeFileIn($a1->value);
        if (!$f) continue;
        $opts = literal($a0->value) ?: [];
        $out[] = ['file' => $f, 'prefix' => trim((string) ($opts['prefix'] ?? ''), '/'), 'line' => $sc->getStartLine(), 'how' => 'group'];
    }
    return $out;
}

function routeWalk(array $stmts, array $ctx, Ctx $c): array {
    $routes = [];
    $verbs = ['get','post','put','patch','delete','options','any','match'];
    foreach ($stmts as $s) {
        $loop = routeLoopOf($s);
        if ($loop !== null) { $routes = array_merge($routes, unrollRouteLoop($s, $loop, $ctx, $c)); continue; }
        if (!($s instanceof Stmt\Expression)) continue;
        // `$genres = [...];` before a loop: a literal the loop can iterate (#184)
        if ($s->expr instanceof Expr\Assign && $s->expr->var instanceof Expr\Variable && is_string($s->expr->var->name)) {
            $v = literal($s->expr->expr);
            if ($v !== null) $GLOBALS['routeVars'][$s->expr->var->name] = $v;
            else unset($GLOBALS['routeVars'][$s->expr->var->name]);
            continue;
        }
        $chain = routeChain($s->expr);
        if (!$chain) continue;
        $local = $ctx; $route = null; $groupBody = null; $resource = null; $localName = ''; $localMw = []; $wheres = [];
        foreach ($chain as [$m, $args, $line]) {
            $lm = strtolower((string)$m);
            if ($lm === 'prefix') { $p = strList($args[0] ?? null)[0] ?? ''; $local['prefix'] = trim($local['prefix'] . '/' . trim($p, '/'), '/'); }
            elseif ($lm === 'middleware') { $mw = []; foreach ($args as $a) $mw = array_merge($mw, strList($a)); if ($route || $resource) $localMw = array_merge($localMw, $mw); else $local['middleware'] = array_merge($local['middleware'], $mw); }
            elseif ($lm === 'withoutmiddleware') { /* recorded as-is */ $local['without_middleware'] = strList($args[0] ?? null); }
            elseif ($lm === 'name' && $resource) {
                $method = strList($args[0] ?? null)[0] ?? '';
                $given = strList($args[1] ?? null)[0] ?? '';
                if ($method !== '' && $given !== '') {
                    if (!is_array($resource['names'])) $resource['names'] = [];
                    $resource['names'][$method] = $given;
                }
            }
            elseif ($lm === 'name' || $lm === 'as') { $n = strList($args[0] ?? null)[0] ?? ''; if ($route) $localName .= $n; else $local['name'] .= $n; }
            elseif ($lm === 'controller') { $local['controller'] = strList($args[0] ?? null)[0] ?? null; }
            elseif ($lm === 'group') {
                $a0 = $args[0] ?? null; $a1 = $args[1] ?? null;
                if ($a0 instanceof Node\Arg && $a0->value instanceof Expr\Array_ && $a1) {
                    $opts = literal($a0->value) ?: [];
                    if (isset($opts['prefix'])) $local['prefix'] = trim($local['prefix'] . '/' . trim((string)$opts['prefix'], '/'), '/');
                    if (isset($opts['middleware'])) $local['middleware'] = array_merge($local['middleware'], (array)$opts['middleware']);
                    if (isset($opts['as'])) $local['name'] .= $opts['as'];
                    $a0 = $a1;
                }
                if ($a0 instanceof Node\Arg && ($a0->value instanceof Expr\Closure)) $groupBody = $a0->value->stmts;
            }
            elseif ($lm === 'webhooks') {
                // spatie/laravel-webhook-client: Route::webhooks('payments/hooks', 'payments')
                $uri = strList($args[0] ?? null)[0] ?? '?';
                $wname = strList($args[1] ?? null)[0] ?? 'default';
                $route = ['methods' => ['POST'], 'uri' => $uri, 'action' => null, 'line' => $line, 'webhook_client' => $wname];
            }
            elseif (in_array($lm, $verbs, true)) {
                $methods = $lm === 'match' ? strList($args[0] ?? null) : [strtoupper($lm)];
                $uriArg = $lm === 'match' ? ($args[1] ?? null) : ($args[0] ?? null);
                $actArg = $lm === 'match' ? ($args[2] ?? null) : ($args[1] ?? null);
                $uri = strList($uriArg)[0] ?? '?';
                $action = null;
                if ($actArg instanceof Node\Arg) {
                    $v = $actArg->value;
                    if ($v instanceof Expr\Array_ && count($v->items) === 2) {
                        $cls = $v->items[0]->value; $mth = $v->items[1]->value;
                        $action = ['class' => ($cls instanceof Expr\ClassConstFetch) ? ltrim(nameStr($cls->class), '\\') : null, 'method' => literal($mth)];
                    } elseif ($v instanceof Scalar\String_) {
                        if (str_contains($v->value, '@')) { [$cl, $mt] = explode('@', $v->value, 2); $action = ['class' => $cl, 'method' => $mt]; }
                        elseif ($local['controller']) $action = ['class' => $local['controller'], 'method' => $v->value];
                    } elseif ($v instanceof Expr\ClassConstFetch) {
                        $action = ['class' => ltrim(nameStr($v->class), '\\'), 'method' => '__invoke'];
                    } elseif ($v instanceof Expr\Closure || $v instanceof Expr\ArrowFunction) {
                        $action = ['closure' => true];
                    } elseif (is_array($lv = literal($v)) && isset($lv['__class__'])) {
                        $action = ['class' => $lv['__class__'], 'method' => '__invoke'];   // $controller bound in an unrolled loop
                    } elseif (is_array($lv) && count($lv) === 2 && isset($lv[0]['__class__']) && is_string($lv[1] ?? null)) {
                        $action = ['class' => $lv[0]['__class__'], 'method' => $lv[1]];
                    } elseif (is_string($lv)) {
                        // 'Controller@'.$method inside an unrolled loop
                        if (str_contains($lv, '@')) { [$cl, $mt] = explode('@', $lv, 2); $action = ['class' => $cl, 'method' => $mt]; }
                        elseif ($local['controller']) $action = ['class' => $local['controller'], 'method' => $lv];
                    }
                }
                $route = ['methods' => $methods, 'uri' => $uri, 'action' => $action, 'line' => $line];
            }
            elseif (in_array($lm, ['apiresource', 'resource', 'apiresources', 'resources'], true)) {
                $optArg = ($lm === 'apiresources' || $lm === 'resources') ? ($args[1] ?? null) : ($args[2] ?? null);
                $optValue = $optArg instanceof Node\Arg ? literal($optArg->value) : null;
                $opts = is_array($optValue) ? $optValue : [];
                $api = $lm === 'apiresource' || $lm === 'apiresources';
                $resource = resourceRegistration($api, resourceItemsFromCall($lm, $args), $line, $opts);
            }
            elseif ($lm === 'only' && $resource) { $resource['only'] = []; foreach ($args as $a) $resource['only'] = array_merge($resource['only'], strList($a)); }
            elseif ($lm === 'except' && $resource) { $resource['except'] = []; foreach ($args as $a) $resource['except'] = array_merge($resource['except'], strList($a)); }
            elseif ($lm === 'parameters' && $resource) {
                $value = ($args[0] ?? null) instanceof Node\Arg ? literal($args[0]->value) : null;
                if (is_array($value)) $resource['parameters'] = array_filter($value, 'is_string');
            }
            elseif ($lm === 'parameter' && $resource) {
                $previous = strList($args[0] ?? null)[0] ?? '';
                $next = strList($args[1] ?? null)[0] ?? '';
                if ($previous !== '' && $next !== '') $resource['parameters'][$previous] = $next;
            }
            elseif ($lm === 'shallow' && $resource) {
                $value = ($args[0] ?? null) instanceof Node\Arg ? literal($args[0]->value) : true;
                $resource['shallow'] = $value !== false;
            }
            elseif ($lm === 'names' && $resource) {
                $value = ($args[0] ?? null) instanceof Node\Arg ? literal($args[0]->value) : null;
                if (is_string($value) || is_array($value)) $resource['names'] = $value;
            }
            elseif ($lm === 'scoped' && $resource) {
                $value = ($args[0] ?? null) instanceof Node\Arg ? literal($args[0]->value) : [];
                $resource['scoped'] = true;
                $resource['binding_fields'] = is_array($value) ? array_filter($value, fn($v) => is_string($v) || $v === null) : [];
            }
            elseif ($route && $lm === 'defaults') {
                $k = ($args[0] ?? null) instanceof Node\Arg ? literal($args[0]->value) : null;
                $v = ($args[1] ?? null) instanceof Node\Arg ? literal($args[1]->value) : null;
                if (is_string($k) && (is_scalar($v) || $v === null)) $route['defaults'][$k] = $v;
            }
            elseif ($route && str_starts_with($lm, 'where')) {
                $a0 = ($args[0] ?? null) instanceof Node\Arg ? literal($args[0]->value) : null;
                $a1 = ($args[1] ?? null) instanceof Node\Arg ? literal($args[1]->value) : null;
                $fixed = ['wherenumber' => '[0-9]+', 'wherealpha' => '[a-zA-Z]+', 'wherealphanumeric' => '[a-zA-Z0-9]+',
                          'whereuuid' => '[\da-fA-F]{8}-[\da-fA-F]{4}-[\da-fA-F]{4}-[\da-fA-F]{4}-[\da-fA-F]{12}',
                          'whereulid' => '[0-7][0-9a-hjkmnp-tv-zA-HJKMNP-TV-Z]{25}'];
                $names = is_array($a0) && $lm !== 'where' ? $a0 : (is_string($a0) ? [$a0] : []);
                if ($lm === 'where' && is_array($a0)) {
                    foreach ($a0 as $k => $v) if (is_string($k) && is_string($v)) $route['wheres'][$k] = $v;
                } elseif ($lm === 'where' && is_string($a0) && is_string($a1)) {
                    $route['wheres'][$a0] = $a1;
                } elseif ($lm === 'wherein' && is_string($a0) && is_array($a1)) {
                    $route['wheres'][$a0] = implode('|', array_map(fn($x) => preg_quote((string)$x, '#'), array_filter($a1, 'is_scalar')));
                } elseif (isset($fixed[$lm])) {
                    foreach ($names as $n) if (is_string($n)) $route['wheres'][$n] = $fixed[$lm];
                }
            }
        }
        if ($route) {
            $route['prefix'] = $local['prefix'];
            $route['full_uri'] = '/' . trim($local['prefix'] . '/' . trim($route['uri'], '/'), '/');
            $route['middleware'] = array_values(array_unique(array_merge($local['middleware'], $localMw)));
            $route['name'] = $local['name'] . $localName;
            $routes[] = $route;
        } elseif ($resource) {
            $routes = array_merge($routes, expandResource($resource, $local, $localMw));
        }
        if ($groupBody !== null) {
            $routes = array_merge($routes, routeWalk($groupBody, $local, $c));
        }
    }
    return $routes;
}


/* ---------------- control skeleton (for deterministic guard/gating analysis) ----------------
 * A compact tree of the statements/expressions that matter for branch evaluation. Every node
 * carries r=[lo,hi): the range of fact indices emitted inside it, so the Python evaluator can
 * mark whole regions dead under an assumption (e.g. "the new-inventory flag is on").
 */
function rng($n, Ctx $c): array { return $c->ranges[spl_object_id($n)] ?? [0, 0]; }

$GLOBALS['branchyMemo'] = [];
function branchy($e): bool {
    $memo = &$GLOBALS['branchyMemo'];
    if (!($e instanceof Node)) return false;
    $id = spl_object_id($e);
    if (isset($memo[$id])) return $memo[$id];
    $r = false;
    if ($e instanceof Expr\Ternary || $e instanceof Expr\BinaryOp\BooleanAnd || $e instanceof Expr\BinaryOp\BooleanOr
        || $e instanceof Expr\BinaryOp\LogicalAnd || $e instanceof Expr\BinaryOp\LogicalOr || $e instanceof Expr\BinaryOp\Coalesce
        || $e instanceof Expr\Match_ || ($e instanceof Expr\Assign && $e->var instanceof Expr\Variable)
        || $e instanceof Expr\Closure || $e instanceof Expr\ArrowFunction) {
        $r = true;
    } else {
        foreach ($e->getSubNodeNames() as $sn) {
            $v = $e->$sn;
            foreach ((is_array($v) ? $v : [$v]) as $x) { if (branchy($x)) { $r = true; break 2; } }
        }
    }
    return $memo[$id] = $r;
}

function skelArgs(array $args, Ctx $c): array {
    $o = [];
    foreach ($args as $a) { $o[] = ($a instanceof Node\Arg) ? skelExpr($a->value, $c) : ['k' => '?']; }
    return $o;
}

function skelExpr($e, Ctx $c): array {
    if ($e === null) return ['k' => 'lit', 'v' => null];
    $r = rng($e, $c);
    if ($e instanceof Scalar\String_ || $e instanceof Scalar\Int_ || $e instanceof Scalar\Float_) return ['k' => 'lit', 'v' => $e->value, 'r' => $r];
    if ($e instanceof Expr\ConstFetch) {
        $n = strtolower($e->name->toString());
        if ($n === 'true') return ['k' => 'lit', 'v' => true, 'r' => $r];
        if ($n === 'false') return ['k' => 'lit', 'v' => false, 'r' => $r];
        if ($n === 'null') return ['k' => 'lit', 'v' => null, 'r' => $r];
        return ['k' => '?', 'r' => $r];
    }
    if ($e instanceof Expr\ClassConstFetch && nameStr($e->name) !== 'class') return ['k' => 'const', 'class' => resolveSpecial(nameStr($e->class), $c), 'n' => nameStr($e->name), 'r' => $r];
    if ($e instanceof Expr\Variable) return is_string($e->name) ? ['k' => 'var', 'n' => $e->name, 'r' => $r] : ['k' => '?', 'r' => $r];
    if ($e instanceof Expr\BooleanNot) return ['k' => 'not', 'x' => skelExpr($e->expr, $c), 'r' => $r];
    if ($e instanceof Expr\BinaryOp\BooleanAnd || $e instanceof Expr\BinaryOp\LogicalAnd) return ['k' => 'and', 'l' => skelExpr($e->left, $c), 'rr' => skelExpr($e->right, $c), 'r' => $r];
    if ($e instanceof Expr\BinaryOp\BooleanOr || $e instanceof Expr\BinaryOp\LogicalOr) return ['k' => 'or', 'l' => skelExpr($e->left, $c), 'rr' => skelExpr($e->right, $c), 'r' => $r];
    if ($e instanceof Expr\BinaryOp\Identical || $e instanceof Expr\BinaryOp\NotIdentical || $e instanceof Expr\BinaryOp\Equal || $e instanceof Expr\BinaryOp\NotEqual) {
        return ['k' => 'cmp', 'op' => $e->getOperatorSigil(), 'l' => skelExpr($e->left, $c), 'rr' => skelExpr($e->right, $c), 'r' => $r];
    }
    if ($e instanceof Expr\BinaryOp\Coalesce) return ['k' => 'coal', 'l' => skelExpr($e->left, $c), 'rr' => skelExpr($e->right, $c), 'r' => $r];
    if ($e instanceof Expr\Ternary) return ['k' => 'tern', 'c' => skelExpr($e->cond, $c), 't' => $e->if ? skelExpr($e->if, $c) : null, 'e' => skelExpr($e->else, $c), 'r' => $r];
    if ($e instanceof Expr\Assign && $e->var instanceof Expr\Variable && is_string($e->var->name)) return ['k' => 'asg', 'n' => $e->var->name, 'x' => skelExpr($e->expr, $c), 'r' => $r];
    if ($e instanceof Expr\Cast\Bool_) return ['k' => 'cast', 'to' => 'bool', 'x' => skelExpr($e->expr, $c), 'r' => $r];
    if ($e instanceof Expr\Cast) return ['k' => 'cast', 'to' => 'other', 'x' => skelExpr($e->expr, $c), 'r' => $r];
    if ($e instanceof Expr\Isset_) return ['k' => '?', 'r' => $r];
    if ($e instanceof Expr\Array_) {
        $o = ['k' => 'arr', 'empty' => count($e->items) === 0, 'r' => $r];
        if (branchy($e)) { $o['ch'] = []; foreach ($e->items as $it) if ($it) $o['ch'][] = skelExpr($it->value, $c); }
        return $o;
    }
    if ($e instanceof Expr\New_) return ['k' => 'new', 'args' => skelArgs($e->args, $c), 'r' => $r];
    if ($e instanceof Expr\Match_) {
        $arms = [];
        foreach ($e->arms as $a) {
            $arms[] = ['conds' => $a->conds === null ? null : array_map(fn($x) => skelExpr($x, $c), $a->conds), 'body' => skelExpr($a->body, $c), 'r' => rng($a->body, $c)];
        }
        return ['k' => 'match', 'c' => skelExpr($e->cond, $c), 'arms' => $arms, 'r' => $r];
    }
    if ($e instanceof Expr\Throw_ || $e instanceof Expr\Exit_) return ['k' => 'term', 'r' => $r];
    if ($e instanceof Expr\Closure) {
        $ps = []; foreach ($e->params as $p) if ($p->var instanceof Expr\Variable && is_string($p->var->name)) $ps[] = $p->var->name;
        return ['k' => 'clo', 'params' => $ps, 'b' => skelStmts($e->stmts, $c), 'r' => $r];
    }
    if ($e instanceof Expr\ArrowFunction) {
        $ps = []; foreach ($e->params as $p) if ($p->var instanceof Expr\Variable && is_string($p->var->name)) $ps[] = $p->var->name;
        return ['k' => 'clo', 'params' => $ps, 'x' => skelExpr($e->expr, $c), 'r' => $r];
    }
    if ($e instanceof Expr\MethodCall || $e instanceof Expr\NullsafeMethodCall || $e instanceof Expr\StaticCall || $e instanceof Expr\FuncCall) {
        $o = ['k' => 'call', 'f' => $c->nodeFact[spl_object_id($e)] ?? null, 'args' => skelArgs($e->args, $c), 'r' => $r];
        if ($e instanceof Expr\FuncCall && $e->name instanceof Node\Name) $o['fn'] = strtolower($e->name->toString());
        if (($e instanceof Expr\MethodCall || $e instanceof Expr\NullsafeMethodCall)) {
            $o['m'] = nameStr($e->name);
            if (branchy($e->var) || $e->var instanceof Expr\MethodCall || $e->var instanceof Expr\FuncCall || $e->var instanceof Expr\StaticCall) $o['recv'] = skelExpr($e->var, $c);
        }
        return $o;
    }
    // anything else: keep children only if they contain branching
    $o = ['k' => '?', 'r' => $r];
    if (branchy($e)) {
        $o['ch'] = [];
        foreach ($e->getSubNodeNames() as $sn) {
            $v = $e->$sn;
            foreach ((is_array($v) ? $v : [$v]) as $x) {
                if ($x instanceof Node\Arg) $x = $x->value;
                if ($x instanceof Expr) $o['ch'][] = skelExpr($x, $c);
            }
        }
    }
    return $o;
}

/** Variables assigned anywhere in a subtree (for havoc at loop/branch joins). */
function assignedVars($n, array &$out): void {
    if (is_array($n)) { foreach ($n as $x) assignedVars($x, $out); return; }
    if (!($n instanceof Node) || $n instanceof Expr\Closure || $n instanceof Expr\ArrowFunction) return;
    if (($n instanceof Expr\Assign || $n instanceof Expr\AssignOp || $n instanceof Expr\AssignRef) && $n->var instanceof Expr\Variable && is_string($n->var->name)) $out[$n->var->name] = true;
    if ($n instanceof Stmt\Foreach_) {
        foreach ([$n->keyVar, $n->valueVar] as $v) if ($v instanceof Expr\Variable && is_string($v->name)) $out[$v->name] = true;
    }
    foreach ($n->getSubNodeNames() as $sn) assignedVars($n->$sn, $out);
}

function skelStmts(array $stmts, Ctx $c): array {
    $o = [];
    foreach ($stmts as $s) $o[] = skelStmt($s, $c);
    return $o;
}

function skelBlock(string $kind, Node $s, array $pre, array $blocks, Ctx $c): array {
    $av = []; assignedVars($blocks, $av);
    return ['k' => 'blk', 'kind' => $kind, 'pre' => $pre, 'b' => array_map(fn($b) => skelStmts($b, $c), $blocks), 'av' => array_keys($av), 'r' => rng($s, $c)];
}

function skelStmt($s, Ctx $c): array {
    $r = rng($s, $c);
    if ($s instanceof Stmt\If_) {
        $ei = [];
        foreach ($s->elseifs as $x) $ei[] = ['c' => skelExpr($x->cond, $c), 'b' => skelStmts($x->stmts, $c), 'r' => rng($x, $c), 'line' => $x->getStartLine()];
        return ['k' => 'if', 'c' => skelExpr($s->cond, $c), 'line' => $s->getStartLine(), 't' => skelStmts($s->stmts, $c), 'tr' => $s->stmts ? [rng($s->stmts[0], $c)[0], rng(end($s->stmts), $c)[1]] : [0, 0],
            'ei' => $ei, 'e' => $s->else ? skelStmts($s->else->stmts, $c) : null, 'er' => $s->else ? rng($s->else, $c) : null, 'r' => $r];
    }
    if ($s instanceof Stmt\Return_) return ['k' => 'ret', 'x' => $s->expr ? skelExpr($s->expr, $c) : null, 'line' => $s->getStartLine(), 'r' => $r];
    if ($s instanceof Stmt\Continue_ || $s instanceof Stmt\Break_) return ['k' => 'brk', 'r' => $r];
    if ($s instanceof Stmt\Expression) {
        $e = $s->expr;
        if ($e instanceof Expr\Throw_ || $e instanceof Expr\Exit_) return ['k' => 'term', 'r' => $r];
        return ['k' => 'x', 'x' => skelExpr($e, $c), 'r' => $r];
    }
    if ($s instanceof Stmt\Foreach_) return skelBlock('foreach', $s, [skelExpr($s->expr, $c)], [$s->stmts], $c);
    if ($s instanceof Stmt\While_) return skelBlock('while', $s, [skelExpr($s->cond, $c)], [$s->stmts], $c);
    if ($s instanceof Stmt\Do_) return skelBlock('do', $s, [], [$s->stmts], $c);
    if ($s instanceof Stmt\For_) return skelBlock('for', $s, [], [$s->stmts], $c);
    if ($s instanceof Stmt\Switch_) return skelBlock('switch', $s, [skelExpr($s->cond, $c)], array_map(fn($k) => $k->stmts, $s->cases), $c);
    if ($s instanceof Stmt\TryCatch) {
        $av = []; assignedVars(array_map(fn($k) => $k->stmts, $s->catches), $av);
        return ['k' => 'try', 'b' => skelStmts($s->stmts, $c), 'catches' => array_map(fn($k) => skelStmts($k->stmts, $c), $s->catches),
            'fin' => $s->finally ? skelStmts($s->finally->stmts, $c) : [], 'av' => array_keys($av), 'r' => $r];
    }
    if ($s instanceof Stmt\Block) return ['k' => 'seq', 'b' => skelStmts($s->stmts, $c), 'r' => $r];
    return ['k' => 'other', 'r' => $r];
}
