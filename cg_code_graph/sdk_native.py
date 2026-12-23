"""Cloud / SaaS SDK systems for Rust, Kotlin, Swift and Dart (#42).

Same node shapes as `sdk_systems` (PHP / TS / Python): `external:s3:<bucket>`, `external:aws:<service>[:resource]`,
`external:gcs:*`, `external:saas:<provider>`, `external:llm:<provider>`, Firebase as `external:gcp:*` /
`external:gcs:*`. Literal, env and config resources; explicit keys vs `auth=ambient`. Heuristic when the
client is an untyped factory.
"""
from __future__ import annotations

import os
import re

from .sdk_systems import _fact, _line_at, _test_path

EXTS = {".rs", ".kt", ".kts", ".swift", ".dart"}
MARK = re.compile(
    r"aws[-_]sdk|aws_sdk_|aws\.sdk\.kotlin|S3Client|google[-_]?cloud|async[-_]openai|openai|"
    r"firebase|Firebase|soto|Soto|stripe|Stripe|GCS|storage\.googleapis",
    re.I,
)

ENV_PATTERNS = [
    re.compile(r"""(?:std\s*::\s*)?env\s*::\s*var\s*\(\s*["']([A-Z][A-Z0-9_]*)["']"""),
    re.compile(r"""System\s*\.\s*getenv\s*\(\s*["']([A-Z][A-Z0-9_]*)["']"""),
    re.compile(r"""ProcessInfo\s*\.\s*processInfo\s*\.\s*environment\s*\[\s*["']([A-Z][A-Z0-9_]*)["']"""),
    re.compile(r"""Platform\s*\.\s*environment\s*\[\s*["']([A-Z][A-Z0-9_]*)["']"""),
    re.compile(r"""String\s*\.\s*fromEnvironment\s*\(\s*["']([A-Z][A-Z0-9_]*)["']"""),
    re.compile(r"""(?:getenv|env)\s*\(\s*["']([A-Z][A-Z0-9_]*)["']"""),
]
LIT = re.compile(r"""["']([A-Za-z0-9][A-Za-z0-9._:/-]{0,200})["']""")
CRED_ENV = re.compile(
    r"""(?:AWS_ACCESS_KEY_ID|AWS_SECRET_ACCESS_KEY|AWS_SESSION_TOKEN|GOOGLE_APPLICATION_CREDENTIALS|"""
    r"""STRIPE_SECRET_KEY|STRIPE_API_KEY|OPENAI_API_KEY|FIREBASE_CREDENTIALS)"""
)


FN_START = re.compile(
    r"(?m)^[ \t]*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:suspend\s+)?"
    r"(?:fn|fun|func|Future(?:<[^>]+>)?)\s+\w+"
)
LOCAL_ASSIGN = re.compile(
    r"""(?:let|var|val|final|const)\s+(?:mut\s+)?([A-Za-z_]\w*)\s*(?::[^=]+)?=\s*([^;\n]+)"""
)
CRED_KEYS = (
    "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN",
    "GOOGLE_APPLICATION_CREDENTIALS", "STRIPE_SECRET_KEY", "STRIPE_API_KEY", "OPENAI_API_KEY",
)


def _env_key(expr: str) -> str | None:
    for rx in ENV_PATTERNS:
        m = rx.search(expr or "")
        if m:
            return m.group(1)
    m = CRED_ENV.search(expr or "")
    return m.group(0) if m and "var" not in (expr or "") and "getenv" not in (expr or "") else None


def _fn_span(text: str, pos: int) -> str:
    starts = [m.start() for m in FN_START.finditer(text)]
    if not starts:
        return text[max(0, pos - 400) : pos + 400]
    lo = 0
    for s in starts:
        if s <= pos:
            lo = s
        else:
            return text[lo:s]
    return text[lo:]


def _locals(chunk: str) -> dict:
    out = {}
    for m in LOCAL_ASSIGN.finditer(chunk):
        if (k := _env_key(m.group(2))):
            out[m.group(1)] = ("env", k)
        elif (r := _resource(m.group(2), {})):
            out[m.group(1)] = r
    return out


def _resource(expr: str, locals_: dict | None = None):
    if not expr:
        return None
    expr = re.split(r"[;,]", expr, 1)[0].strip()
    if (k := _env_key(expr)):
        return ("env", k)
    name = re.match(r"\s*([A-Za-z_]\w*)\s*$", expr or "")
    if name and locals_ and name.group(1) in locals_:
        return locals_[name.group(1)]
    m = LIT.search(expr)
    if not m:
        return None
    v = m.group(1)
    if v.startswith(("http://", "https://")):
        return None
    return ("lit", v)


def _creds_in(text: str) -> tuple[str, list[str], bool]:
    keys = []
    for k in CRED_KEYS:
        if re.search(rf"""(?:var|getenv|environment|fromEnvironment)\s*[\(\[]\s*["']?{k}""", text):
            keys.append(k)
        elif re.search(rf"""\b{k}\b""", text) and _env_key(text) == k:
            keys.append(k)
    # literal keys written in source (never stored)
    literal = bool(re.search(r"""(?:secretAccessKey|accessKeyId|api_key|apiKey)\s*[:=]\s*["'][A-Za-z0-9_\-]{8,}["']""", text))
    if literal:
        return "explicit", keys, True
    if keys:
        return "explicit", keys, False
    return "ambient", [], False


def _bucket_near(text: str, pos: int, window: int = 400, locals_: dict | None = None):
    chunk = text[pos : pos + window]
    for field in ("bucket", "Bucket", "bucketName"):
        m = re.search(rf"""{field}\s*[:=(]\s*([^,)\n]{{0,160}})""", chunk)
        if m:
            r = _resource(m.group(1), locals_)
            if r:
                return r
    m = re.search(r"""\.bucket\s*\(\s*([^)]{0,160})\)""", chunk)
    return _resource(m.group(1), locals_) if m else None


def _queue_near(text: str, pos: int, locals_: dict | None = None):
    chunk = text[pos : pos + 400]
    m = re.search(r"""(?:queue_url|queueUrl|QueueUrl)\s*[:=(]\s*([^,)\n]{0,160})""", chunk)
    return _resource(m.group(1), locals_) if m else None


def _secret_near(text: str, pos: int, locals_: dict | None = None):
    chunk = text[pos : pos + 400]
    m = re.search(r"""(?:secret_id|secretId|SecretId)\s*[:=(]\s*([^,)\n]{0,160})""", chunk)
    return _resource(m.group(1), locals_) if m else None


def _add(facts, rel, text, pos, protocol, service, resource, op, via, auth, creds, literal=False, endpoint=None):
    if _test_path(rel):
        return
    f = _fact(rel, _line_at(text, pos), protocol, service, resource, op, via, auth, creds, endpoint)
    if not f:
        return
    if literal:
        f["literal_credential"] = True
        f["auth"] = "explicit"
    f["ensure_env"] = True
    if resource is None and protocol in ("s3", "gcs", "azure-blob"):
        return
    facts.append(f)


def collect_file(rel: str, text: str) -> list:
    facts: list = []
    ext = os.path.splitext(rel)[1].lower()

    def at(pos: int):
        chunk = _fn_span(text, pos)
        return chunk, _locals(chunk), _creds_in(chunk)

    # ---- object storage / AWS
    s3ish = bool(re.search(r"aws[-_]?sdk[-_]?s3|aws_sdk_s3|aws\.sdk\.kotlin\.services\.s3|S3Client|AWSS3|SotoS3", text))
    if s3ish:
        via = {".rs": "aws-sdk-s3", ".kt": "aws-sdk-kotlin", ".kts": "aws-sdk-kotlin",
               ".swift": "soto", ".dart": "aws-dart"}.get(ext, "aws-sdk")
        for m in re.finditer(r"""(?:put_object|putObject|PutObject|get_object|getObject|GetObject|delete_object|deleteObject)\s*[<(]?""", text):
            chunk, loc, (auth, creds, literal) = at(m.start())
            res = _bucket_near(text, m.start(), locals_=loc)
            op = m.group(0).split("(")[0].split("<")[0]
            ep = None
            em = re.search(r"""(?:endpoint(?:_url)?|endpointUrl)\s*[:=(]\s*["'](https?://[^"']+)["']""", chunk)
            if em:
                ep = em.group(1)
            _add(facts, rel, text, m.start(), "s3", None, res, op, via, auth, creds, literal, ep)
        for m in re.finditer(r"""S3Client\s*(?:::|\()\s*(?:builder|from_conf|new)?""", text):
            chunk, loc, (auth, creds, literal) = at(m.start())
            res = _bucket_near(text, m.start(), 600, loc)
            ep = None
            em = re.search(r"""(?:endpoint(?:_url)?|endpointUrl)\s*[:=(]\s*["'](https?://[^"']+)["']""", chunk)
            if em:
                ep = em.group(1)
            if res:
                _add(facts, rel, text, m.start(), "s3", None, res, "S3Client", via, auth, creds, literal, ep)

    if re.search(r"aws[-_]?sdk[-_]?sqs|aws_sdk_sqs|aws\.sdk\.kotlin\.services\.sqs|SQSClient", text):
        via = "aws-sdk-sqs" if ext == ".rs" else "aws-sdk-kotlin" if ext in (".kt", ".kts") else "aws-sdk"
        for m in re.finditer(r"""(?:send_message|sendMessage|SendMessage)\s*[<(]?""", text):
            _chunk, loc, (auth, creds, literal) = at(m.start())
            res = _queue_near(text, m.start(), loc)
            _add(facts, rel, text, m.start(), "aws", "sqs", res, "send_message", via, auth, creds, literal)

    if re.search(r"aws[-_]?sdk[-_]?secretsmanager|secretsmanager|SecretsManager", text):
        via = "aws-sdk-secretsmanager" if ext == ".rs" else "aws-sdk"
        for m in re.finditer(r"""(?:get_secret_value|getSecretValue|GetSecretValue)\s*[<(]?""", text):
            _chunk, loc, (auth, creds, literal) = at(m.start())
            res = _secret_near(text, m.start(), loc)
            _add(facts, rel, text, m.start(), "aws", "secretsmanager", res, "get_secret_value", via, auth, creds, literal)

    if re.search(r"google[-_]?cloud[-_]?storage|google_cloud_storage|StorageClient|GCSClient", text):
        via = "google-cloud-storage"
        for m in re.finditer(r"""(?:\.bucket|bucket\s*\(|getBucket)\s*\(?\s*([^)\n]{0,160})""", text):
            _chunk, loc, (auth, creds, literal) = at(m.start())
            res = _resource(m.group(1), loc) or _bucket_near(text, m.start(), locals_=loc)
            _add(facts, rel, text, m.start(), "gcs", None, res, "bucket", via, auth, creds, literal)

    # ---- SaaS / LLM
    if re.search(r"\bstripe\b|Stripe\( |Stripe\.api", text, re.I):
        for m in re.finditer(r"""(?:Charge|PaymentIntent|Customer)\s*(?:::|\.)\s*(?:create|Create)\s*\(""", text):
            chunk, _loc, (_auth, creds, literal) = at(m.start())
            stripe_creds = [k for k in creds if "STRIPE" in k] or (
                ["STRIPE_SECRET_KEY"] if "STRIPE_SECRET_KEY" in chunk else [])
            a = "explicit" if stripe_creds or literal else "unknown"
            _add(facts, rel, text, m.start(), "saas", "stripe", None, "Charge.create", "stripe", a,
                 stripe_creds, literal)

    if re.search(r"async[-_]openai|async_openai|openai_dart|OpenAI\(", text):
        via = "async-openai" if ext == ".rs" else "openai"
        added = False
        for m in re.finditer(r"""(?:chat\s*\(\s*\)|completions\s*\(\s*\)|ChatCompletion|create_chat|createChat)""", text):
            chunk, _loc, (_auth, creds, literal) = at(m.start())
            ocreds = ["OPENAI_API_KEY"] if "OPENAI_API_KEY" in chunk else [k for k in creds if "OPENAI" in k]
            a = "explicit" if ocreds or literal else "ambient"
            _add(facts, rel, text, m.start(), "llm", "openai", None, "chat.completions", via, a, ocreds, literal)
            added = True
        if not added and re.search(r"Client\s*::\s*(?:new|from_env)|OpenAI\(", text):
            chunk, _loc, (_auth, creds, literal) = at(0)
            ocreds = ["OPENAI_API_KEY"] if "OPENAI_API_KEY" in text else []
            a = "explicit" if ocreds or literal else "ambient"
            _add(facts, rel, text, 0, "llm", "openai", None, "Client", via, a, ocreds, literal)

    # ---- Firebase (mobile / server)
    if re.search(r"firebase_storage|FirebaseStorage|Firebase\.storage|Storage\.storage", text):
        for m in re.finditer(r"""(?:\.bucket|ref\s*\(|reference\s*\()\s*\(?\s*([^)\n]{0,120})""", text):
            _chunk, loc, (auth, creds, literal) = at(m.start())
            res = _resource(m.group(1), loc)
            if res:
                _add(facts, rel, text, m.start(), "gcs", None, res, "bucket", "firebase-storage", auth, creds, literal)
        if not any(f["protocol"] == "gcs" for f in facts):
            # default bucket from FIREBASE / GCS env
            ek = "FIREBASE_STORAGE_BUCKET" if "FIREBASE_STORAGE_BUCKET" in text else (
                "GCS_BUCKET" if "GCS_BUCKET" in text else None)
            if ek:
                auth, creds, literal = _creds_in(text)
                _add(facts, rel, text, 0, "gcs", None, ("env", ek), "bucket", "firebase-storage", auth, creds, literal)

    fm = re.search(
        r"FirebaseMessaging\s*(?:\.\s*(?:getInstance|instance)|(?:\s*\.\s*instance)?\s*\.\s*send)"
        r"|Messaging\s*\.\s*messaging\s*\(",
        text,
    )
    if fm:
        chunk, _loc, (auth, creds, literal) = at(fm.start())
        _add(facts, rel, text, fm.start(), "gcp", "fcm", None, "send", "firebase-messaging",
             "ambient" if auth == "ambient" else auth, creds, literal)

    if re.search(r"firebase_auth|FirebaseAuth|Auth\.auth", text) and "firebase" in text.lower():
        auth, creds, literal = _creds_in(text)
        _add(facts, rel, text, 0, "gcp", "firebase-auth", None, "verify", "firebase-auth",
             "ambient" if auth == "ambient" else auth, creds, literal)

    if re.search(r"cloud_firestore|FirebaseFirestore|Firebase\.firestore|Firestore\.firestore", text):
        auth, creds, literal = _creds_in(text)
        m = re.search(r"""\.collection\s*\(\s*["']([^"']+)["']""", text)
        res = ("lit", m.group(1)) if m else None
        _add(facts, rel, text, m.start() if m else 0, "gcp", "firestore", res, "collection", "firebase-firestore",
             "ambient" if auth == "ambient" else auth, creds, literal)

    return facts


def collect(root) -> list:
    facts = []
    skip = {"vendor", "target", "build", "dist", ".dart_tool", ".gradle", "Pods", ".build", "node_modules"}
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in skip and not d.startswith(".")]
        for fn in fns:
            ext = os.path.splitext(fn)[1].lower()
            if ext not in EXTS:
                continue
            p = os.path.join(dp, fn)
            try:
                if os.path.getsize(p) > 1_500_000:
                    continue
                text = open(p, errors="replace").read()
            except OSError:
                continue
            if not MARK.search(text):
                continue
            rel = os.path.relpath(p, root).replace(os.sep, "/")
            facts += collect_file(rel, text)
    return facts
