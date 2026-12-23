"""Message brokers part 2 (#137): cloud queues, STOMP, ZeroMQ, JetStream, more clients, config / IaC names,
wrappers, and Nest microservice transports.

Same endpoint model as brokers.py. Scan calls `apply_part2` after the part-1 language passes.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from .core.model import HEURISTIC, RESOLVED
from .presets import skip_dirs

JS_EXT = (".ts", ".tsx", ".js", ".mjs", ".cjs", ".mts", ".cts")
CPP_EXT = (".cc", ".cpp", ".cxx", ".c++", ".C")
ENV_FILES = (".env.example", ".env.sample", ".env.dist", ".env.template", ".env.defaults")
CONFIG_NAMES = {
    "application.yml", "application.yaml", "application.properties",
    "values.yaml", "values.yml",
}
IAC_NAMES = re.compile(
    r"(?:^|/)(?:serverless\.ya?ml|template\.ya?ml|samconfig\.toml|cdk\.json|"
    r".+\.tf|keda.+\.ya?ml|.+-scaledobject\.ya?ml|scaledobject\.ya?ml)$",
    re.I,
)


def _args(src, paren, limit=3000):
    from .brokers import _args as a
    return a(src, paren, limit)


def _kw(args, name):
    from .brokers import _kw as k
    return k(args, name)


def _key(obj, name):
    from .brokers import _key as k
    return k(obj, name)


def _strlit(e):
    from .brokers import _strlit as s
    return s(e)


def _list(e):
    from .brokers import _list as l
    return l(e)


def _tail(name):
    """Queue / topic / ARN / URL -> the last path or colon segment."""
    if not name:
        return name
    n = str(name).strip().strip("'\"")
    n = n.split("?")[0]
    if n.startswith("arn:"):
        n = n.rsplit(":", 1)[-1]
        if "/" in n:
            n = n.rsplit("/", 1)[-1]
        return n
    if "/" in n:
        n = n.rstrip("/").rsplit("/", 1)[-1]
    return n


def _flatten(obj, prefix=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _flatten(v, f"{prefix}.{k}" if prefix else str(k))
    elif isinstance(obj, list):
        return
    elif obj is not None and not isinstance(obj, bool):
        yield prefix, str(obj)


def load_config_index(root: Path) -> dict:
    """Topic / queue / env names from application.*, Helm values, and example env files. Never reads `.env`."""
    out = {}
    skip = skip_dirs("common")
    try:
        import yaml
    except ImportError:
        yaml = None
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in skip and not d.startswith(".")]
        for fn in fns:
            rel = os.path.relpath(os.path.join(dp, fn), root)
            path = Path(dp) / fn
            try:
                text = path.read_text(encoding="utf-8", errors="replace")[:200000]
            except OSError:
                continue
            if fn in ENV_FILES or fn.endswith(".env.example"):
                for line in text.splitlines():
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, _, v = line.partition("=")
                    k, v = k.strip(), v.strip().strip("'\"")
                    if k and v and not k.endswith(("SECRET", "PASSWORD", "TOKEN", "KEY")):
                        out.setdefault(k, v)
                continue
            if fn == "application.properties" or fn.endswith(".properties") and "application" in fn:
                for line in text.splitlines():
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, _, v = line.partition("=")
                    out.setdefault(k.strip(), v.strip())
                continue
            if fn in CONFIG_NAMES or (fn in ("values.yaml", "values.yml") or "/charts/" in rel.replace("\\", "/")):
                if yaml is None:
                    continue
                try:
                    data = yaml.safe_load(text)
                except Exception:
                    continue
                if isinstance(data, dict):
                    for k, v in _flatten(data):
                        if k and v:
                            out.setdefault(k, v)
                            out.setdefault(k.split(".")[-1], v)
    return out


def apply_part2(scan, files, libs):
    scan.config_index()
    for f in files:
        src = scan.s.text(f)
        fl = libs.get(f) or set()
        if f.endswith(JS_EXT):
            _js(scan, f, src)
        elif f.endswith(".py"):
            _py(scan, f, src)
        elif f.endswith((".kt", ".kts", ".java")):
            _jvm(scan, f, src, fl)
        elif f.endswith(".go"):
            _go(scan, f, src, fl)
        elif f.endswith(".rs"):
            _rust_amqprs(scan, f, src, fl)
        elif f.endswith(".dart"):
            _dart(scan, f, src)
        elif f.endswith(".swift"):
            _swift(scan, f, src)
        elif f.endswith(CPP_EXT) or f.endswith((".hpp", ".h")):
            _cpp(scan, f, src)
        _stomp(scan, f, src)
        _zeromq(scan, f, src)
        _jetstream(scan, f, src)
        _cloud(scan, f, src)
    _wrappers(scan, files)
    _nest(scan, files)
    _iac(scan)
    return scan.st


# ------------------------------------------------------------------ helpers
def _val(scan, f, pos, expr):
    return scan.value(f, pos, expr)


def _send(scan, proto, name, conf, f, pos, lib, how, role="publish", **attrs):
    if proto in ("sqs", "sns", "pubsub", "servicebus", "eventhub") and name:
        name = _tail(name) if conf == RESOLVED or (name and ("/" in name or name.startswith("arn:"))) else name
        if name:
            name = _tail(name)
    scan.send(proto, name, conf, f, pos, lib, how, role=role, **attrs)
    scan.used.add(proto)


def _recv(scan, proto, name, conf, f, pos, handler, lib, how, **attrs):
    if proto in ("sqs", "sns", "pubsub", "servicebus", "eventhub") and name:
        name = _tail(name)
    scan.recv(proto, name, conf, f, pos, handler, lib, how, **attrs)
    scan.used.add(proto)


def _hint(src, *needles):
    low = src.lower()
    return any(n.lower() in low for n in needles)


# ------------------------------------------------------------------ cloud queues
_SQS_SEND = re.compile(
    r"(?:SendMessage(?:Command|BatchCommand)?|send_message|sendMessage|SendMessageAsync)\s*\("
)
_SQS_RECV = re.compile(
    r"(?:ReceiveMessage(?:Command)?|receive_message|receiveMessage|ReceiveMessageAsync)\s*\("
)
_SNS_PUB = re.compile(r"(?:Publish(?:Command|BatchCommand)?|publish)\s*\(")
_EB_PUT = re.compile(r"(?:PutEvents(?:Command)?|put_events|putEvents)\s*\(")
_PUBSUB_PUB = re.compile(
    r"(?:\.topic\s*\(\s*([^)]+)\)\s*\.\s*publish|\.publish\s*\(|publisher\.publish|Publish(?:Async)?)\s*\("
)


def _queue_from_args(scan, f, pos, a):
    for key in ("QueueUrl", "queueUrl", "QueueName", "queueName", "queue", "Queue"):
        v = _kw(a, key) or _key(a[0], key) if a else None
        if v:
            return _val(scan, f, pos, v)
    if a:
        # boto3 send_message(QueueUrl=...) already handled; positional URL
        for x in a:
            lit = _strlit(x)
            if lit and ("sqs" in lit or lit.startswith("http") or "/" in lit or lit):
                if "QueueUrl" in "".join(a) or "sqs" in (lit or "") or True:
                    vv, cc = _val(scan, f, pos, x)
                    if vv:
                        return vv, cc
    return None, None


def _cloud(scan, f, src):
    if not _hint(src, "sqs", "sns", "eventbridge", "pubsub", "pub/sub", "servicebus", "service bus",
                 "eventhub", "event hub", "SendMessage", "PutEvents", "SqsListener"):
        return
    # SQS send / receive
    if _hint(src, "sqs", "SendMessage", "ReceiveMessage", "send_message", "receive_message"):
        for m in _SQS_SEND.finditer(src):
            if scan.s.masked(f, m.start()):
                continue
            a = _args(src, m.end() - 1)
            v, c = _queue_from_args(scan, f, m.start(), a)
            if v is None and a:
                # AWS SDK v3: send(new SendMessageCommand({ QueueUrl }))
                obj = a[0] if a else ""
                q = _key(obj, "QueueUrl") or _key(obj, "QueueName")
                if q:
                    v, c = _val(scan, f, m.start(), q)
            _send(scan, "sqs", v, c, f, m.start(), "aws-sqs", m.group(0).rstrip("("), role="enqueue")
        for m in _SQS_RECV.finditer(src):
            if scan.s.masked(f, m.start()):
                continue
            a = _args(src, m.end() - 1)
            v, c = _queue_from_args(scan, f, m.start(), a)
            if v is None and a:
                q = _key(a[0], "QueueUrl") or _key(a[0], "QueueName")
                if q:
                    v, c = _val(scan, f, m.start(), q)
            _recv(scan, "sqs", v, c, f, m.start(), scan.fn_at(f, m.start()), "aws-sqs", m.group(0).rstrip("("))
        for m in re.finditer(r"@SqsListener\s*\(", src):
            if scan.s.masked(f, m.start()):
                continue
            a = _args(src, m.end() - 1)
            h = scan.annotated_fn(f, src, m.end()) if hasattr(scan, "annotated_fn") else scan.fn_at(f, m.start())
            qs = _kw(a, "value") or _kw(a, "queueNames") or (a[0] if a else None)
            for q in _list(qs or ""):
                v, c = _val(scan, f, m.start(), q)
                _recv(scan, "sqs", v, c, f, m.start(), h or scan.fn_at(f, m.start()), "spring-cloud-aws", "@SqsListener")
    # SNS
    if _hint(src, "sns", "TopicArn", "PublishCommand"):
        for m in re.finditer(r"(?:PublishCommand|publish|PublishAsync)\s*\(", src):
            if scan.s.masked(f, m.start()):
                continue
            window = src[max(0, m.start() - 80): m.start() + 200]
            if "sns" not in window.lower() and "TopicArn" not in src[m.start(): m.start() + 250] and "PublishCommand" not in m.group(0):
                continue
            a = _args(src, m.end() - 1)
            topic = None
            if a:
                topic = _kw(a, "TopicArn") or _kw(a, "topicArn") or _key(a[0], "TopicArn") or _key(a[0], "Topic")
                if topic is None and "PublishCommand" in m.group(0):
                    topic = _key(a[0], "TopicArn")
            if topic is None:
                continue
            v, c = _val(scan, f, m.start(), topic)
            _send(scan, "sns", v, c, f, m.start(), "aws-sns", "Publish")
        for m in re.finditer(r"(?:Subscribe(?:Command)?|subscribe)\s*\(", src):
            if scan.s.masked(f, m.start()) or "sns" not in src.lower():
                continue
            a = _args(src, m.end() - 1)
            topic = (_kw(a, "TopicArn") or _key(a[0], "TopicArn") if a else None)
            if not topic:
                continue
            v, c = _val(scan, f, m.start(), topic)
            _recv(scan, "sns", v, c, f, m.start(), scan.fn_at(f, m.start()), "aws-sns", "Subscribe")
    # EventBridge
    if _hint(src, "eventbridge", "PutEvents", "put_events"):
        for m in _EB_PUT.finditer(src):
            if scan.s.masked(f, m.start()):
                continue
            a = _args(src, m.end() - 1)
            blob = a[0] if a else ""
            entries = _key(blob, "Entries") or blob
            srcs = re.findall(r"""(?:Source|source)\s*[:=]\s*([^,}\n]+)""", entries)
            types = re.findall(r"""(?:DetailType|detailType|detail_type)\s*[:=]\s*([^,}\n]+)""", entries)
            if not srcs and not types:
                _send(scan, "eventbridge", "default/{type}", HEURISTIC, f, m.start(), "aws-eventbridge", "PutEvents")
                continue
            for i, s_expr in enumerate(srcs or ["'default'"]):
                sv, sc = _val(scan, f, m.start(), s_expr)
                tv, tc = _val(scan, f, m.start(), types[i] if i < len(types) else (types[0] if types else "'{type}'"))
                name = f"{sv or '{source}'}/{tv or '{type}'}"
                _send(scan, "eventbridge", name, HEURISTIC if HEURISTIC in (sc, tc) else (sc or RESOLVED),
                      f, m.start(), "aws-eventbridge", "PutEvents")
        for m in re.finditer(r"""(?:detail-type|detailType|DetailType)\s*[:=]\s*\[?\s*['\"]([^'\"]+)['\"]""", src):
            if "eventbridge" not in src.lower() and "EventBus" not in src and "source" not in src.lower():
                continue
            src_m = re.search(r"""(?:source)\s*[:=]\s*\[?\s*['\"]([^'\"]+)['\"]""", src[max(0, m.start() - 200): m.start() + 50])
            name = f"{src_m.group(1) if src_m else '*'}/{m.group(1)}"
            _recv(scan, "eventbridge", name, RESOLVED, f, m.start(), scan.fn_at(f, m.start()), "aws-eventbridge", "rule")
    # Google Pub/Sub
    if _hint(src, "pubsub", "pub/sub", "PubSub", "publisher.Publish", "topic("):
        for m in re.finditer(r"""(?:\.topic|Topic)\s*\(\s*([^)]+)\)\s*\.\s*(?:publish|Publish)""", src):
            if scan.s.masked(f, m.start()):
                continue
            v, c = _val(scan, f, m.start(), m.group(1))
            _send(scan, "pubsub", v, c, f, m.start(), "google-pubsub", "topic.publish")
        for m in re.finditer(r"""(?:publisher\.publish|Publisher\.publish|topic\.publish)\s*\(\s*([^,\n)]+)""", src, re.I):
            if scan.s.masked(f, m.start()):
                continue
            v, c = _val(scan, f, m.start(), m.group(1))
            if v and ("projects/" in str(v) or "/" in str(v) or True):
                _send(scan, "pubsub", v, c, f, m.start(), "google-pubsub", "publish")
        for m in re.finditer(r"""(?:\.subscription|Subscription)\s*\(\s*([^)]+)\)""", src):
            if scan.s.masked(f, m.start()):
                continue
            v, c = _val(scan, f, m.start(), m.group(1))
            _recv(scan, "pubsub", v, c, f, m.start(), scan.fn_at(f, m.start()), "google-pubsub", "subscription")
        for m in re.finditer(r"""subscriber\.subscribe\s*\(\s*([^,\n)]+)""", src):
            if scan.s.masked(f, m.start()):
                continue
            v, c = _val(scan, f, m.start(), m.group(1))
            _recv(scan, "pubsub", v, c, f, m.start(), scan.fn_at(f, m.start()), "google-pubsub", "subscribe")
    # Azure Service Bus / Event Hubs
    if _hint(src, "ServiceBus", "servicebus", "service bus"):
        for m in re.finditer(r"""createSender\s*\(\s*([^)]+)\)""", src):
            if scan.s.masked(f, m.start()):
                continue
            v, c = _val(scan, f, m.start(), m.group(1))
            # sender itself is not a send; look for sendMessages nearby in the same function
            fn, lo, hi = scan.s.fn_bounds(f, m.start())
            body = src[lo:hi]
            if re.search(r"sendMessages|send_messages|\.send\s*\(", body):
                _send(scan, "servicebus", v, c, f, m.start(), "azure-servicebus", "createSender")
        for m in re.finditer(r"""createReceiver\s*\(\s*([^,)]+)""", src):
            if scan.s.masked(f, m.start()):
                continue
            v, c = _val(scan, f, m.start(), m.group(1))
            _recv(scan, "servicebus", v, c, f, m.start(), scan.fn_at(f, m.start()), "azure-servicebus", "createReceiver")
        for m in re.finditer(r"""(?:send_messages|sendMessages)\s*\(""", src):
            if scan.s.masked(f, m.start()):
                continue
            # queue name from createSender in the same function
            fn, lo, hi = scan.s.fn_bounds(f, m.start())
            sm = re.search(r"""createSender\s*\(\s*([^)]+)\)""", src[lo:hi])
            if sm:
                v, c = _val(scan, f, m.start(), sm.group(1))
                _send(scan, "servicebus", v, c, f, m.start(), "azure-servicebus", "sendMessages")
    if _hint(src, "EventHub", "eventhub", "Event Hub"):
        for m in re.finditer(r"""(?:EventHubProducerClient|EventHubConsumerClient)\s*\(""", src):
            a = _args(src, m.end() - 1)
            producer = "Producer" in m.group(0)
            # JS: Producer(connectionString, eventHubName); Consumer(group, connectionString, eventHubName)
            if producer:
                positional = a[1] if len(a) > 1 else (a[0] if a else None)
            else:
                positional = a[2] if len(a) > 2 else (a[1] if len(a) > 1 else (a[0] if a else None))
            hub = _kw(a, "eventhub_name") or _kw(a, "eventHubName") or positional
            v, c = _val(scan, f, m.start(), hub) if hub else (None, None)
            if "Producer" in m.group(0):
                fn, lo, hi = scan.s.fn_bounds(f, m.start())
                if re.search(r"send(?:Batch|_batch)?\s*\(", src[lo:hi]):
                    _send(scan, "eventhub", v, c, f, m.start(), "azure-eventhub", "EventHubProducerClient")
            else:
                _recv(scan, "eventhub", v, c, f, m.start(), scan.fn_at(f, m.start()), "azure-eventhub",
                      "EventHubConsumerClient")
        for m in re.finditer(r"""(?:createProducer|createConsumer)\s*\(""", src):
            fn, lo, hi = scan.s.fn_bounds(f, m.start())
            hm = re.search(r"""eventHubName\s*[:=]\s*([^,}\n]+)""", src[max(0, m.start() - 200): m.start() + 200])
            v, c = _val(scan, f, m.start(), hm.group(1)) if hm else (None, None)
            if "Producer" in m.group(0):
                _send(scan, "eventhub", v, c, f, m.start(), "azure-eventhub", m.group(0).rstrip("("))
            else:
                _recv(scan, "eventhub", v, c, f, m.start(), scan.fn_at(f, m.start()), "azure-eventhub",
                      m.group(0).rstrip("("))


# ------------------------------------------------------------------ STOMP / Spring messaging
def _stomp(scan, f, src):
    if not _hint(src, "stomp", "Stomp", "@MessageMapping", "SimpMessagingTemplate", "convertAndSend",
                 "@SendTo", "stompjs", "@stomp"):
        return
    for m in re.finditer(r"""(?:subscribe|Subscribe)\s*\(\s*([^,\n)]+)""", src):
        if scan.s.masked(f, m.start()):
            continue
        window = src[max(0, m.start() - 60): m.start()]
        if not re.search(r"stomp|client|Stomp", window + src[max(0, m.start() - 200):m.start()], re.I) \
                and "stomp" not in src.lower():
            continue
        v, c = _val(scan, f, m.start(), m.group(1))
        _recv(scan, "stomp", v, c, f, m.start(), scan.fn_at(f, m.start()), "stomp", "subscribe")
    for m in re.finditer(r"""(?:\.send|\.publish|convertAndSend(?:ToUser)?)\s*\(\s*([^,\n)]+)""", src):
        if scan.s.masked(f, m.start()):
            continue
        dest = m.group(1)
        lit = _strlit(dest) or ""
        if not (lit.startswith("/") or "topic" in src.lower() or "stomp" in src.lower()
                or "SimpMessaging" in src or "convertAndSend" in m.group(0)):
            continue
        if "convertAndSend" not in m.group(0) and "stomp" not in src.lower() and "SimpMessaging" not in src:
            continue
        v, c = _val(scan, f, m.start(), dest)
        _send(scan, "stomp", v, c, f, m.start(), "stomp", m.group(0).split("(")[0].strip())
    for m in re.finditer(r"""@(MessageMapping|SubscribeMapping|SendTo)\s*\(\s*([^)]+)\)""", src):
        if scan.s.masked(f, m.start()):
            continue
        a = _args(src, src.find("(", m.start()))
        dest = a[0] if a else m.group(2)
        v, c = _val(scan, f, m.start(), dest)
        h = scan.annotated_fn(f, src, m.end()) if hasattr(scan, "annotated_fn") else scan.fn_at(f, m.start())
        if m.group(1) == "SendTo":
            _send(scan, "stomp", v, c, f, m.start(), "spring-messaging", "@SendTo")
        else:
            _recv(scan, "stomp", v, c, f, m.start(), h or scan.fn_at(f, m.start()), "spring-messaging",
                  f"@{m.group(1)}")


# ------------------------------------------------------------------ ZeroMQ
def _zeromq(scan, f, src):
    if not _hint(src, "zmq", "zeromq", "ZeroMQ", "cppzmq", "zmq::", "Socket(zmq", "socket(zmq"):
        return
    for m in re.finditer(r"""\.(bind|connect)\s*\(\s*([^)]+)\)""", src):
        if scan.s.masked(f, m.start()):
            continue
        v, c = _val(scan, f, m.start(), m.group(2).split(",")[0])
        if m.group(1) == "bind":
            _recv(scan, "zmq", v, c, f, m.start(), scan.fn_at(f, m.start()), "zeromq", "bind")
        else:
            _send(scan, "zmq", v, c, f, m.start(), "zeromq", "connect", role="connect")
    for m in re.finditer(
            r"""(?:setsockopt(?:_string)?|set(?:SockOpt)?|setsockopt_string)\s*\(\s*(?:[^,\n]*SUBSCRIBE[^,\n]*|zmq\.SUBSCRIBE)\s*,\s*([^)]+)\)""",
            src):
        if scan.s.masked(f, m.start()):
            continue
        v, c = _val(scan, f, m.start(), m.group(1))
        _recv(scan, "zmq-pubsub", v if v else "*", c or HEURISTIC, f, m.start(), scan.fn_at(f, m.start()),
              "zeromq", "SUBSCRIBE")
    for m in re.finditer(r"""\.(?:send_multipart|send_string|sendMultipart|send)\s*\(\s*([^,\n)]+)""", src):
        if scan.s.masked(f, m.start()):
            continue
        # PUB topic is the first frame when SUBSCRIBE is used in the project
        v, c = _val(scan, f, m.start(), m.group(1))
        if v:
            _send(scan, "zmq-pubsub", v, c, f, m.start(), "zeromq", m.group(0).split("(")[0].strip())


# ------------------------------------------------------------------ JetStream
def _jetstream(scan, f, src):
    if not _hint(src, "jetstream", "JetStream", "js.publish", "pull_subscribe", "pullSubscribe", "jsm"):
        # still catch js.publish when nats is imported
        if "nats" not in src.lower() and "jetstream" not in src.lower():
            return
    for m in re.finditer(r"""(?:\bjs|\bjetstream|\bjsm)\s*\.\s*(publish|Publish)\s*\(\s*([^,\n)]+)""", src):
        if scan.s.masked(f, m.start()):
            continue
        v, c = _val(scan, f, m.start(), m.group(2))
        _send(scan, "nats", v, c, f, m.start(), "jetstream", "js.publish()", role="publish")
    for m in re.finditer(
            r"""(?:\bjs|\bjetstream)\s*\.\s*(subscribe|Subscribe|pull_subscribe|pullSubscribe|PullSubscribe)\s*\(\s*([^,\n)]+)""",
            src):
        if scan.s.masked(f, m.start()):
            continue
        a = _args(src, src.find("(", m.start() + len(m.group(1))))
        v, c = _val(scan, f, m.start(), m.group(2))
        durable = None
        if a:
            durable = _kw(a, "durable") or _key(a[1], "durable") if len(a) > 1 else _kw(a, "durable")
        group = _val(scan, f, m.start(), durable)[0] if durable else None
        _recv(scan, "nats", v, c, f, m.start(), scan.fn_at(f, m.start()), "jetstream", f"js.{m.group(1)}()",
              group=group)
    # stream subjects declared in config / JS addStream({ subjects: [...] })
    for m in re.finditer(r"""subjects\s*[:=]\s*\[([^\]]+)\]""", src):
        if "stream" not in src.lower() and "jetstream" not in src.lower():
            continue
        for t in _list("[" + m.group(1) + "]"):
            v, c = _val(scan, f, m.start(), t)
            if v:
                _recv(scan, "nats", v, c, f, m.start(), scan.fn_at(f, m.start()) or scan.module_of(f),
                      "jetstream", "stream subjects")


# ------------------------------------------------------------------ JS / Python extras already partly in part 1
def _js(scan, f, src):
    # JetStream on nats.js: js.publish / jetstream()
    if "jetstream" in src.lower() or re.search(r"\bjs\.", src):
        _jetstream(scan, f, src)


def _py(scan, f, src):
    if "jetstream" in src or "pull_subscribe" in src:
        _jetstream(scan, f, src)


# ------------------------------------------------------------------ JVM (Java + extra Kotlin)
def _jvm(scan, f, src, fl):
    java = f.endswith(".java")
    # Spring listeners on Java (Kotlin already handled in kt_file)
    if java or "@KafkaListener" in src or "@RabbitListener" in src:
        for m in re.finditer(r"@(KafkaListener|RabbitListener|SqsListener)\s*\(", src):
            if scan.s.masked(f, m.start()):
                continue
            if not java and m.group(1) != "SqsListener":
                continue          # Kotlin part 1 already recorded these
            a = _args(src, m.end() - 1)
            h = scan.annotated_fn(f, src, m.end())
            if h is None:
                h = scan.fn_at(f, m.start())
            if m.group(1) == "KafkaListener":
                ts = _kw(a, "topics") or _kw(a, "topicPattern") or (a[0] if a and "=" not in a[0] else None)
                g = _kw(a, "groupId")
                from .brokers import _kt_arr, _regex_glob
                for t in _list(_kt_arr(ts)):
                    v, c = _val(scan, f, m.start(), t)
                    if _kw(a, "topicPattern") and v:
                        v, c = _regex_glob(v), HEURISTIC
                    _recv(scan, "kafka", v, c, f, m.start(), h, "spring-kafka", "@KafkaListener",
                          group=_val(scan, f, m.start(), g)[0] if g else None)
            elif m.group(1) == "SqsListener":
                qs = _kw(a, "value") or _kw(a, "queueNames") or (a[0] if a else None)
                from .brokers import _kt_arr
                for q in _list(_kt_arr(qs)):
                    v, c = _val(scan, f, m.start(), q)
                    _recv(scan, "sqs", v, c, f, m.start(), h, "spring-cloud-aws", "@SqsListener")
            elif m.group(1) == "RabbitListener":
                from .brokers import _kt_arr
                qs = _kw(a, "queues") or (a[0] if a and "=" not in (a[0] or "") else None)
                for q in _list(_kt_arr(qs)):
                    qid = scan.queue_id(f, m.start(), q)
                    if qid:
                        scan.consumes.append((qid, h, f, m.start(), "spring-amqp", "@RabbitListener"))
                        scan.used.add("amqp")
    if not java and not fl:
        # still pick Spring sends
        pass
    # kafka-clients / KafkaTemplate
    if java or "kafka" in fl or "KafkaTemplate" in src or "KafkaProducer" in src:
        for m in re.finditer(r"""(?:\.send|kafkaTemplate\.send|template\.send)\s*\(\s*(?:new\s+ProducerRecord(?:<[^>]*>)?\s*\(\s*)?([^,\n)]+)""", src):
            if scan.s.masked(f, m.start()):
                continue
            if not re.search(r"kafka|Producer|KafkaTemplate|template", src[max(0, m.start() - 40): m.start() + 10], re.I) \
                    and "kafka" not in fl and "Kafka" not in src:
                continue
            v, c = _val(scan, f, m.start(), m.group(1))
            _send(scan, "kafka", v, c, f, m.start(), "kafka-clients", "send()", role="produce")
        for m in re.finditer(r"""\.subscribe\s*\(\s*(?:Arrays\.asList\s*\(|List\.of\s*\(|Collections\.singleton(?:List)?\s*\()?([^)]+)""", src):
            if scan.s.masked(f, m.start()) or "KafkaConsumer" not in src and "kafka" not in fl:
                continue
            for t in _list(m.group(1).rstrip(")")):
                v, c = _val(scan, f, m.start(), t)
                _recv(scan, "kafka", v, c, f, m.start(), scan.fn_at(f, m.start()), "kafka-clients", "subscribe()")
    # RabbitMQ Java client + Spring AMQP
    if java or "amqp" in fl or "rabbitmq" in src.lower() or "RabbitTemplate" in src:
        for m in re.finditer(r"""\.basicPublish\s*\(""", src):
            if scan.s.masked(f, m.start()):
                continue
            a = _args(src, m.end() - 1)
            if len(a) < 2:
                continue
            e1, c1 = _val(scan, f, m.start(), _kw(a, "exchange") or a[0])
            k1, c2 = _val(scan, f, m.start(), _kw(a, "routingKey") or a[1])
            scan.amqp_send(f, m.start(), e1, k1, HEURISTIC if HEURISTIC in (c1, c2) else RESOLVED,
                           "amqp-client", "basicPublish()")
            scan.used.add("amqp")
        for m in re.finditer(r"""\.basicConsume\s*\(""", src):
            if scan.s.masked(f, m.start()):
                continue
            a = _args(src, m.end() - 1)
            if not a:
                continue
            qid = scan.queue_id(f, m.start(), _kw(a, "queue") or a[0])
            if qid:
                cb = next((x for x in a[1:] if re.fullmatch(r"[\w.]+", x.strip()) and x.strip() not in ("true", "false")), None)
                scan.consumes.append((qid, scan.handler(f, m.start(), cb), f, m.start(), "amqp-client", "basicConsume()"))
                scan.used.add("amqp")
        for m in re.finditer(r"""\.queueBind\s*\(""", src):
            if scan.s.masked(f, m.start()):
                continue
            a = _args(src, m.end() - 1)
            if len(a) >= 2:
                scan.amqp_bind(f, m.start(), a[0], a[1], a[2] if len(a) > 2 else '""')
        for m in re.finditer(r"""(?:rabbitTemplate|amqpTemplate|template)\.convertAndSend\s*\(""", src):
            if scan.s.masked(f, m.start()):
                continue
            a = _args(src, m.end() - 1)
            if len(a) >= 3:
                e1, c1 = _val(scan, f, m.start(), a[0])
                k1, c2 = _val(scan, f, m.start(), a[1])
            elif len(a) >= 2:
                e1, c1, k1, c2 = "", RESOLVED, *_val(scan, f, m.start(), a[0])
            else:
                continue
            scan.amqp_send(f, m.start(), e1, k1, HEURISTIC if HEURISTIC in (c1, c2) else RESOLVED,
                           "spring-amqp", "convertAndSend()")
            scan.used.add("amqp")
        for m in re.finditer(r"""\.queueDeclare\s*\(""", src):
            a = _args(src, m.end() - 1)
            q = a[0] if a else None
            # named declare is enough for later consume via queue name
            if q:
                scan.queue_id(f, m.start(), q)


# ------------------------------------------------------------------ Go
def _go(scan, f, src, fl):
    if not fl and not _hint(src, "sarama", "kafka", "amqp", "nats", "mqtt", "ProducerMessage", "kafka-go"):
        return
    # sarama / kafka-go / confluent
    for m in re.finditer(r"""(?:ProducerMessage|kafka\.Message)\s*\{([^}]{0,400})\}""", src):
        tm = re.search(r"""Topic\s*:\s*([^,}\n]+)""", m.group(1))
        if tm:
            v, c = _val(scan, f, m.start(), tm.group(1))
            _send(scan, "kafka", v, c, f, m.start(), "sarama / kafka-go", "Produce", role="produce")
    for m in re.finditer(r"""TopicPartition\s*:\s*(?:kafka\.)?TopicPartition\s*\{([^}]*)\}""", src):
        tm = re.search(r"""Topic\s*:\s*&?([^,}\n]+)""", m.group(1))
        if tm:
            expr = tm.group(1).strip()
            v, c = _val(scan, f, m.start(), expr)
            _send(scan, "kafka", v, c, f, m.start(), "confluent-kafka-go", "Produce", role="produce")
    for m in re.finditer(r"""\.Subscribe(?:Topics)?\s*\(\s*([^,\n)]+)""", src):
        if scan.s.masked(f, m.start()):
            continue
        if "kafka" not in src.lower() and "sarama" not in src.lower() and "kafka" not in fl:
            continue
        arg = m.group(1).strip()
        topics = _list(arg) if arg.startswith(("[]", "[")) or "[]string" in src[m.start():m.end() + 20] else [arg]
        if arg.startswith("[]string"):
            inner = re.search(r"\{([^}]*)\}", src[m.start(): m.start() + 200])
            topics = _list("[" + inner.group(1) + "]") if inner else topics
        for t in topics:
            v, c = _val(scan, f, m.start(), t)
            _recv(scan, "kafka", v, c, f, m.start(), scan.fn_at(f, m.start()), "kafka-go", "Subscribe")
    for m in re.finditer(r"""ConsumePartition\s*\(\s*([^,\n)]+)""", src):
        v, c = _val(scan, f, m.start(), m.group(1))
        _recv(scan, "kafka", v, c, f, m.start(), scan.fn_at(f, m.start()), "sarama", "ConsumePartition")
    # amqp091-go
    if "amqp" in fl or "amqp091" in src or "streadway/amqp" in src:
        for m in re.finditer(r"""\.Publish(?:WithContext)?\s*\(""", src):
            if scan.s.masked(f, m.start()):
                continue
            a = _args(src, m.end() - 1)
            # Publish(exchange, key, mandatory, immediate, msg) or PublishWithContext(ctx, exchange, key, ...)
            if a and re.search(r"ctx|context", a[0], re.I) and len(a) >= 3:
                ex, key = a[1], a[2]
            elif len(a) >= 2:
                ex, key = a[0], a[1]
            else:
                continue
            e1, c1 = _val(scan, f, m.start(), ex)
            k1, c2 = _val(scan, f, m.start(), key)
            scan.amqp_send(f, m.start(), e1, k1, HEURISTIC if HEURISTIC in (c1, c2) else RESOLVED,
                           "amqp091-go", "Publish()")
            scan.used.add("amqp")
        for m in re.finditer(r"""\.Consume(?:WithContext)?\s*\(""", src):
            if scan.s.masked(f, m.start()):
                continue
            a = _args(src, m.end() - 1)
            q = a[1] if a and re.search(r"ctx|context", a[0], re.I) and len(a) > 1 else (a[0] if a else None)
            qid = scan.queue_id(f, m.start(), q) if q else None
            if qid:
                scan.consumes.append((qid, scan.fn_at(f, m.start()), f, m.start(), "amqp091-go", "Consume()"))
                scan.used.add("amqp")
        for m in re.finditer(r"""\.QueueBind\s*\(""", src):
            a = _args(src, m.end() - 1)
            if len(a) >= 3:
                scan.amqp_bind(f, m.start(), a[0], a[1], a[2])
        for m in re.finditer(r"""\.ExchangeDeclare\s*\(""", src):
            a = _args(src, m.end() - 1)
            if len(a) >= 2:
                ex, _c = _val(scan, f, m.start(), a[0])
                t = _strlit(a[1])
                if ex and t:
                    scan.exch_type.setdefault(ex, t)
    # nats.go
    if "nats" in fl or "nats.go" in src or re.search(r"\bnats\.", src):
        for m in re.finditer(r"""\.(Publish|Request)\s*\(\s*([^,\n)]+)""", src):
            if scan.s.masked(f, m.start()):
                continue
            v, c = _val(scan, f, m.start(), m.group(2))
            _send(scan, "nats", v, c, f, m.start(), "nats.go", m.group(1),
                  role="request" if m.group(1) == "Request" else "publish")
        for m in re.finditer(r"""\.(Subscribe|QueueSubscribe|ChanSubscribe)\s*\(\s*([^,\n)]+)""", src):
            if scan.s.masked(f, m.start()):
                continue
            a = _args(src, m.end() - 1)
            v, c = _val(scan, f, m.start(), m.group(2))
            cb = a[1] if a and len(a) > 1 and m.group(1) == "Subscribe" else (a[2] if a and len(a) > 2 else None)
            group = _val(scan, f, m.start(), a[1])[0] if m.group(1) == "QueueSubscribe" and a and len(a) > 1 else None
            _recv(scan, "nats", v, c, f, m.start(), scan.handler(f, m.start(), cb), "nats.go", m.group(1), group=group)
    # paho.mqtt.golang
    if "mqtt" in fl or "paho.mqtt" in src:
        for m in re.finditer(r"""\.Publish\s*\(\s*([^,\n)]+)""", src):
            if scan.s.masked(f, m.start()):
                continue
            v, c = _val(scan, f, m.start(), m.group(1))
            _send(scan, "mqtt", v, c, f, m.start(), "paho.mqtt.golang", "Publish")
        for m in re.finditer(r"""\.Subscribe\s*\(\s*([^,\n)]+)""", src):
            if scan.s.masked(f, m.start()):
                continue
            a = _args(src, m.end() - 1)
            v, c = _val(scan, f, m.start(), m.group(1))
            cb = a[2] if a and len(a) > 2 else None
            _recv(scan, "mqtt", v, c, f, m.start(), scan.handler(f, m.start(), cb), "paho.mqtt.golang", "Subscribe")


# ------------------------------------------------------------------ Rust amqprs
def _rust_amqprs(scan, f, src, fl):
    if "amqprs" not in src and "amqp" not in fl:
        return
    if "amqprs" not in src and "BasicPublishArguments" not in src and "QueueBindArguments" not in src:
        return
    for m in re.finditer(r"""BasicPublishArguments\s*::\s*new\s*\(\s*([^,]+)\s*,\s*([^)]+)\)""", src):
        if scan.s.masked(f, m.start()):
            continue
        from .brokers import _rs_str
        e1, c1 = _val(scan, f, m.start(), _rs_str(m.group(1)))
        k1, c2 = _val(scan, f, m.start(), _rs_str(m.group(2)))
        scan.amqp_send(f, m.start(), e1, k1, HEURISTIC if HEURISTIC in (c1, c2) else RESOLVED,
                       "amqprs", "BasicPublishArguments::new")
        scan.used.add("amqp")
    for m in re.finditer(r"""QueueBindArguments\s*::\s*new\s*\(\s*([^,]+)\s*,\s*([^,]+)\s*,\s*([^)]+)\)""", src):
        from .brokers import _rs_str
        scan.amqp_bind(f, m.start(), _rs_str(m.group(1)), _rs_str(m.group(2)), _rs_str(m.group(3)))
        scan.used.add("amqp")
    for m in re.finditer(
            r"""(?:let\s+)?(?:\(([^)]+)\)|(\w+))\s*=\s*[\w.:]*queue_declare\s*\(""", src):
        if scan.s.masked(f, m.start()):
            continue
        a = _args(src, src.find("(", m.end() - 1))
        from .brokers import _rs_str
        qexpr = None
        if a:
            # queue_declare(channel, QueueDeclareArguments::new("q")...) or queue_declare("q")
            inner = re.search(r"""QueueDeclareArguments\s*::\s*(?:new|default)\s*\(\s*([^)]*)\)""", src[m.start(): m.start() + 300])
            qexpr = inner.group(1) if inner and inner.group(1).strip() else (a[0] if a else None)
        qid = scan.queue_id(f, m.start(), _rs_str(qexpr) if qexpr else '""')
        # tuple destructure: first name is the queue
        var = None
        if m.group(1):
            var = m.group(1).split(",")[0].strip()
        elif m.group(2):
            var = m.group(2)
        if qid and var:
            scan._amqprs_queues = getattr(scan, "_amqprs_queues", {})
            scan._amqprs_queues[(f, var)] = qid
    for m in re.finditer(r"""\.basic_consume\s*\(""", src):
        if scan.s.masked(f, m.start()):
            continue
        a = _args(src, m.end() - 1)
        from .brokers import _rs_str
        q = None
        blob = " ".join(a)
        qm = re.search(r"""BasicConsumeArguments\s*::\s*new\s*\(\s*([^,)]+)""", blob)
        if qm:
            q = _rs_str(qm.group(1))
        elif a:
            q = _rs_str(a[0])
        qid = scan.queue_id(f, m.start(), q) if q else None
        if qid is None and q:
            qid = getattr(scan, "_amqprs_queues", {}).get((f, q.strip()))
        if qid:
            scan.consumes.append((qid, scan.fn_at(f, m.start()), f, m.start(), "amqprs", "basic_consume()"))
            scan.used.add("amqp")


# ------------------------------------------------------------------ Dart / Swift / C++
def _dart(scan, f, src):
    if _hint(src, "mqtt_client", "MqttClient", "mqtt"):
        for m in re.finditer(r"""\.publishMessage\s*\(\s*([^,\n)]+)""", src):
            v, c = _val(scan, f, m.start(), m.group(1))
            _send(scan, "mqtt", v, c, f, m.start(), "mqtt_client", "publishMessage")
        for m in re.finditer(r"""\.subscribe\s*\(\s*([^,\n)]+)""", src):
            v, c = _val(scan, f, m.start(), m.group(1))
            _recv(scan, "mqtt", v, c, f, m.start(), scan.fn_at(f, m.start()), "mqtt_client", "subscribe")
    if _hint(src, "dart_amqp", "amqp"):
        for m in re.finditer(r"""\.publish\s*\(\s*([^,]+)\s*,\s*([^,\n)]+)""", src):
            e1, c1 = _val(scan, f, m.start(), m.group(1))
            k1, c2 = _val(scan, f, m.start(), m.group(2))
            scan.amqp_send(f, m.start(), e1, k1, HEURISTIC if HEURISTIC in (c1, c2) else RESOLVED, "dart_amqp", "publish")
            scan.used.add("amqp")
        for m in re.finditer(r"""\.consume\s*\(\s*([^,\n)]+)""", src):
            qid = scan.queue_id(f, m.start(), m.group(1))
            if qid:
                scan.consumes.append((qid, scan.fn_at(f, m.start()), f, m.start(), "dart_amqp", "consume"))
                scan.used.add("amqp")


def _swift(scan, f, src):
    if _hint(src, "CocoaMQTT", "mqtt"):
        for m in re.finditer(r"""\.publish\s*\(\s*([^,\n)]+)""", src):
            v, c = _val(scan, f, m.start(), m.group(1))
            _send(scan, "mqtt", v, c, f, m.start(), "CocoaMQTT", "publish")
        for m in re.finditer(r"""\.subscribe\s*\(\s*([^,\n)]+)""", src):
            v, c = _val(scan, f, m.start(), m.group(1))
            _recv(scan, "mqtt", v, c, f, m.start(), scan.fn_at(f, m.start()), "CocoaMQTT", "subscribe")
    if _hint(src, "NATS", "nats"):
        for m in re.finditer(r"""\.publish\s*\(\s*([^,\n)]+)""", src):
            v, c = _val(scan, f, m.start(), m.group(1))
            _send(scan, "nats", v, c, f, m.start(), "NATS.swift", "publish")
        for m in re.finditer(r"""\.subscribe\s*\(\s*([^,\n)]+)""", src):
            v, c = _val(scan, f, m.start(), m.group(1))
            _recv(scan, "nats", v, c, f, m.start(), scan.fn_at(f, m.start()), "NATS.swift", "subscribe")


def _cpp(scan, f, src):
    if _hint(src, "rdkafka", "RdKafka", "librdkafka"):
        for m in re.finditer(r"""rd_kafka_producev?\s*\(""", src):
            if scan.s.masked(f, m.start()):
                continue
            a = _args(src, m.end() - 1)
            topic = next((x for x in a[1:] if _strlit(x) or (x or "").strip()[:1] in "\"'`"), a[1] if len(a) > 1 else (a[0] if a else None))
            v, c = _val(scan, f, m.start(), topic) if topic else (None, None)
            _send(scan, "kafka", v, c, f, m.start(), "librdkafka", "rd_kafka_produce", role="produce")
        for m in re.finditer(r"""(?:produce|Produce)\s*\(\s*([^,\n)]+)""", src):
            if "rd_kafka_produce" in src[max(0, m.start() - 12): m.start() + 8]:
                continue
            v, c = _val(scan, f, m.start(), m.group(1))
            _send(scan, "kafka", v, c, f, m.start(), "librdkafka", "produce", role="produce")
        for m in re.finditer(r"""\.subscribe\s*\(\s*([^)]+)\)""", src):
            arg = m.group(1)
            inner = re.search(r"\{([^}]*)\}", arg)
            topics = _list("[" + inner.group(1) + "]") if inner else [arg]
            for t in topics:
                v, c = _val(scan, f, m.start(), t)
                _recv(scan, "kafka", v, c, f, m.start(), scan.fn_at(f, m.start()), "librdkafka", "subscribe")
    if _hint(src, "paho::mqtt", "mqtt::", "async_client"):
        for m in re.finditer(r"""(?:publish|Publish)\s*\(\s*([^,\n)]+)""", src):
            v, c = _val(scan, f, m.start(), m.group(1))
            _send(scan, "mqtt", v, c, f, m.start(), "paho.mqtt.cpp", "publish")
        for m in re.finditer(r"""(?:subscribe|Subscribe)\s*\(\s*([^,\n)]+)""", src):
            v, c = _val(scan, f, m.start(), m.group(1))
            _recv(scan, "mqtt", v, c, f, m.start(), scan.fn_at(f, m.start()), "paho.mqtt.cpp", "subscribe")
    if _hint(src, "zmq", "cppzmq"):
        _zeromq(scan, f, src)


# ------------------------------------------------------------------ wrappers + Nest
def _wrappers(scan, files):
    """Follow repository wrappers that prefix / forward a topic argument to a library publish / subscribe."""
    wrappers = []          # (class_or_fn, method, proto, prefix, param, kind send|recv, file)
    for f in files:
        src = scan.s.text(f)
        # class Mqtt { publish(topic) { client.publish(this.base + topic) } }  /  prefix + topic
        for m in re.finditer(
                r"""(?:publish|send|subscribe)\s*\(\s*(?:[\w.]+\s+)?(\w+)[^)]*\)\s*(?:async\s*)?\{([\s\S]{0,800}?)\}""",
                src):
            param, body = m.group(1), m.group(2)
            lib = re.search(
                r"""\.(publish|send|subscribe|Publish|Subscribe)\s*\(\s*([^,\n)]+)""", body)
            if not lib:
                continue
            arg = lib.group(2)
            if param not in arg:
                continue
            prefix = ""
            pm = re.search(rf"""(?:this\.|self\.)?(\w+)\s*\+\s*{re.escape(param)}|{re.escape(param)}\s*\+\s*(?:this\.|self\.)?(\w+)""", arg)
            pref_expr = None
            if pm:
                pref_expr = pm.group(1) or pm.group(2)
            elif re.search(rf"""\$\{{(?:this\.|self\.)?\w+\}}{re.escape(param)}|`[^`]*\$\{{[^}}]+\}}[^`]*{re.escape(param)}""", arg):
                tm = re.search(r"\$\{(?:this\.|self\.)?(\w+)\}", arg)
                pref_expr = tm.group(1) if tm else None
            if pref_expr:
                pv, _c = _val(scan, f, m.start(), pref_expr)
                if pv is None:
                    # field assignment
                    fm = re.search(rf"""(?:this\.|self\.)?{re.escape(pref_expr)}\s*=\s*([^;\n]+)""", src)
                    if fm:
                        pv, _c = _val(scan, f, m.start(), fm.group(1))
                prefix = pv or ""
            proto = None
            if "mqtt" in src.lower():
                proto = "mqtt"
            elif "nats" in src.lower():
                proto = "nats"
            elif "kafka" in src.lower():
                proto = "kafka"
            elif "amqp" in src.lower() or "rabbit" in src.lower():
                proto = "amqp"
            if proto is None:
                continue
            kind = "recv" if "subscribe" in lib.group(1).lower() else "send"
            wrappers.append((f, m.start(), proto, prefix, param, kind, lib.group(1)))
    if not wrappers:
        return
    # call sites: mqtt.publish("x") / this.mqtt.publish(t)
    for f in files:
        src = scan.s.text(f)
        for wf, wpos, proto, prefix, param, kind, meth in wrappers:
            # method name
            head = scan.s.text(wf)[max(0, wpos - 40): wpos + 20]
            nm = "subscribe" if kind == "recv" else "publish"
            if "send(" in head:
                nm = "send"
            for m in re.finditer(rf"""(?:(?:this|self)\.\w+|\b\w+)\s*\.\s*{nm}\s*\(\s*([^,\n)]+)""", src):
                if scan.s.masked(f, m.start()):
                    continue
                # skip the wrapper definition itself
                if f == wf and abs(m.start() - wpos) < 80:
                    continue
                v, c = _val(scan, f, m.start(), m.group(1))
                if v is None:
                    continue
                name = f"{prefix}{v}" if prefix and not str(v).startswith(prefix) else v
                if kind == "send":
                    if proto == "amqp":
                        scan.amqp_send(f, m.start(), "", name, c or HEURISTIC, "wrapper", f"wrapper.{nm}")
                    else:
                        _send(scan, proto if proto != "amqp" else "amqp", name, c or HEURISTIC, f, m.start(),
                              "wrapper", f"wrapper.{nm}")
                else:
                    _recv(scan, proto if proto != "redis" else "redis-pubsub", name, c or HEURISTIC, f, m.start(),
                          scan.fn_at(f, m.start()), "wrapper", f"wrapper.{nm}")
                scan.st["wrapper_calls_followed"] += 1


def _nest(scan, files):
    """@MessagePattern / @EventPattern over Kafka / RMQ / MQTT / NATS become the matching broker endpoints."""
    transport = None
    blob = ""
    for f in files:
        if f.endswith(JS_EXT):
            blob += scan.s.text(f) + "\n"
    if re.search(r"Transport\.KAFKA|@nestjs/microservices", blob):
        if "Transport.KAFKA" in blob or "kafka" in blob.lower() and "microservice" in blob.lower():
            transport = transport or "kafka"
        if "Transport.RMQ" in blob or "Transport.REDIS" in blob:
            transport = "amqp" if "Transport.RMQ" in blob else transport
        if "Transport.MQTT" in blob:
            transport = "mqtt"
        if "Transport.NATS" in blob:
            transport = "nats"
    if "Transport.KAFKA" in blob:
        transport = "kafka"
    elif "Transport.RMQ" in blob:
        transport = "amqp"
    elif "Transport.MQTT" in blob:
        transport = "mqtt"
    elif "Transport.NATS" in blob:
        transport = "nats"
    if not transport:
        return
    for f in files:
        if not f.endswith(JS_EXT):
            continue
        src = scan.s.text(f)
        for m in re.finditer(r"""@(MessagePattern|EventPattern)\s*\(\s*([^)]+)\)""", src):
            if scan.s.masked(f, m.start()):
                continue
            a = _args(src, src.find("(", m.start()))
            v, c = _val(scan, f, m.start(), a[0] if a else m.group(2))
            h = scan.fn_at(f, m.end())
            # method after decorator
            mm = re.search(r"\b(?:async\s+)?(\w+)\s*\(", src[m.end(): m.end() + 200])
            if mm:
                h = scan.s.handler(mm.group(1), f) or h
            if transport == "amqp":
                _recv(scan, "amqp", f"queue:{v}" if v else v, c, f, m.start(), h, "nestjs", f"@{m.group(1)}")
            else:
                _recv(scan, transport, v, c, f, m.start(), h, "nestjs", f"@{m.group(1)}")
        for m in re.finditer(r"""(?:this\.\w+|client)\s*\.\s*(send|emit)\s*\(\s*([^,\n)]+)""", src):
            if scan.s.masked(f, m.start()) or "@nestjs/microservices" not in blob and "ClientProxy" not in blob \
                    and "ClientKafka" not in blob and "ClientRMQ" not in blob:
                if "ClientsModule" not in blob:
                    continue
            v, c = _val(scan, f, m.start(), m.group(2))
            if transport == "amqp":
                scan.amqp_send(f, m.start(), "", v, c, "nestjs", f"ClientProxy.{m.group(1)}")
            else:
                _send(scan, transport, v, c, f, m.start(), "nestjs", f"ClientProxy.{m.group(1)}",
                      role="request" if m.group(1) == "send" else "publish")


# ------------------------------------------------------------------ IaC
def _iac_handler(scan, hint):
    if not hint:
        return None
    hint = hint.strip().strip("'\"")
    short = hint.replace("\\", "/").split("/")[-1]
    short = short.split(".")[-1]
    ids = scan.s.by_name.get(short) or []
    if len(ids) == 1:
        return ids[0]
    same = [i for i in ids if hint.split(".")[0] in (scan.b.nodes[i].file or "")]
    return (same or ids)[0] if (same or ids) else None


def _file_node(scan, rel):
    for nid, n in scan.b.nodes.items():
        if n.file == rel and n.kind in ("file", "module", "script"):
            return nid
    for nid, n in scan.b.nodes.items():
        if n.file == rel:
            return nid
    found = scan.module_of(rel)
    if found:
        return found
    return scan.b.add_node("file", rel, name=rel, file=rel, line=1)


def _iac(scan):
    skip = skip_dirs("common")
    root = scan.root
    try:
        import yaml
    except ImportError:
        yaml = None
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in skip and not d.startswith(".")]
        for fn in fns:
            rel = os.path.relpath(os.path.join(dp, fn), root).replace("\\", "/")
            low = fn.lower()
            path = Path(dp) / fn
            interesting = (
                low in ("serverless.yml", "serverless.yaml", "template.yml", "template.yaml")
                or low.endswith(".tf")
                or "keda" in low or "scaledobject" in low
                or low.endswith((".yml", ".yaml")) and ("serverless" in rel or "sam" in rel or "keda" in rel)
            )
            if not interesting:
                # CDK TypeScript
                if not (low.endswith((".ts", ".js")) and ("cdk" in rel or "lib/" in rel)):
                    continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")[:250000]
            except OSError:
                continue
            handler = _file_node(scan, rel)
            # serverless / SAM YAML
            if yaml and low.endswith((".yml", ".yaml")):
                try:
                    data = yaml.safe_load(text)
                except Exception:
                    data = None
                if isinstance(data, dict):
                    fns_map = data.get("functions") or (data.get("Resources") if data.get("Transform") or "AWS::Serverless" in text else None)
                    if isinstance(fns_map, dict):
                        for _name, spec in fns_map.items():
                            if not isinstance(spec, dict):
                                continue
                            props = spec.get("Properties") if "Properties" in spec else spec
                            if not isinstance(props, dict):
                                continue
                            h = _iac_handler(scan, props.get("handler") or props.get("Handler")) or handler
                            events = props.get("events") or props.get("Events") or {}
                            ev_iter = events.items() if isinstance(events, dict) else enumerate(events if isinstance(events, list) else [])
                            for _ek, ev in ev_iter:
                                if not isinstance(ev, dict):
                                    continue
                                kind = next(iter(ev), "") if ev else ""
                                body = ev.get(kind) if kind in ev else ev
                                if not isinstance(body, dict):
                                    body = ev
                                blob = str(ev).lower() + str(body).lower()
                                if "sqs" in blob or kind.lower() == "sqs":
                                    q = body.get("arn") or body.get("queue") or body.get("Queue") or ev.get("arn")
                                    if isinstance(q, dict):
                                        q = q.get("Fn::GetAtt") or q.get("Ref") or str(q)
                                    _recv(scan, "sqs", _tail(str(q)) if q else None, HEURISTIC, rel, 0, h,
                                          "iac", "serverless sqs")
                                elif "sns" in blob:
                                    t = body.get("topic") or body.get("Topic") or body.get("arn")
                                    _recv(scan, "sns", _tail(str(t)) if t else None, HEURISTIC, rel, 0, h, "iac", "serverless sns")
                                elif "eventbridge" in blob or "schedule" not in blob and "pattern" in blob:
                                    pat = body.get("pattern") or body.get("Pattern") or {}
                                    detail = None
                                    source = None
                                    if isinstance(pat, dict):
                                        dt = pat.get("detail-type") or pat.get("detailType")
                                        srcs = pat.get("source")
                                        detail = dt[0] if isinstance(dt, list) and dt else dt
                                        source = srcs[0] if isinstance(srcs, list) and srcs else srcs
                                    name = f"{source or '*'}/{detail or '*'}"
                                    _recv(scan, "eventbridge", name, HEURISTIC, rel, 0, h, "iac", "eventbridge")
                                elif "stream" in blob or "kinesis" in blob:
                                    pass
            # Terraform
            if low.endswith(".tf"):
                for m in re.finditer(
                        r'resource\s+"aws_lambda_event_source_mapping"\s+"[^"]+"\s*\{([\s\S]*?)\n\}', text):
                    body = m.group(1)
                    ev = re.search(r'event_source_arn\s*=\s*([^\n]+)', body)
                    fn = re.search(r'function_name\s*=\s*([^\n]+)', body)
                    h = _iac_handler(scan, _strlit(fn.group(1).strip()) if fn else None) or handler
                    arn = ev.group(1) if ev else ""
                    lit = _strlit(arn.strip()) or arn
                    if "sqs" in lit.lower() or "sqs" in body.lower():
                        _recv(scan, "sqs", _tail(lit), HEURISTIC, rel, 0, h, "terraform", "event_source_mapping")
                    elif "kinesis" in lit.lower():
                        pass
                for m in re.finditer(
                        r'resource\s+"aws_sns_topic_subscription"\s+"[^"]+"\s*\{([\s\S]*?)\n\}', text):
                    body = m.group(1)
                    top = re.search(r'topic_arn\s*=\s*([^\n]+)', body)
                    proto = re.search(r'protocol\s*=\s*"(\w+)"', body)
                    lit = _strlit((top.group(1) if top else "").strip()) or (top.group(1) if top else "")
                    _recv(scan, "sns", _tail(lit), HEURISTIC, rel, 0, handler, "terraform", "sns subscription")
                    if proto and proto.group(1) == "sqs":
                        ep = re.search(r'endpoint\s*=\s*([^\n]+)', body)
                        if ep:
                            _recv(scan, "sqs", _tail(_strlit(ep.group(1).strip()) or ep.group(1)), HEURISTIC,
                                  rel, 0, handler, "terraform", "sns->sqs")
                for m in re.finditer(
                        r'resource\s+"google_pubsub_subscription"\s+"[^"]+"\s*\{([\s\S]*?)\n\}', text):
                    body = m.group(1)
                    top = re.search(r'topic\s*=\s*([^\n]+)', body)
                    lit = _strlit((top.group(1) if top else "").strip()) or (top.group(1) if top else "")
                    _recv(scan, "pubsub", _tail(lit), HEURISTIC, rel, 0, handler, "terraform", "pubsub subscription")
                for m in re.finditer(r'resource\s+"aws_sqs_queue"\s+"([^"]+)"', text):
                    scan.used.add("sqs")
            # KEDA ScaledObject
            if "ScaledObject" in text or "keda" in low:
                for m in re.finditer(r"type:\s*(\S+)[\s\S]{0,400}?metadata:\s*\{?([\s\S]{0,400}?)(?:\n\s*-|\n\s*\w+:|$)", text):
                    kind, meta = m.group(1).strip(), m.group(2)
                    topic = None
                    for key in ("topic", "topics", "queueName", "queue", "subject", "stream"):
                        km = re.search(rf"{key}:\s*['\"]?([^\s'\"]+)", meta)
                        if km:
                            topic = km.group(1)
                            break
                    proto = {"kafka": "kafka", "rabbitmq": "amqp", "aws-sqs-queue": "sqs",
                             "aws-sqs": "sqs", "nats-jetstream": "nats", "nats": "nats",
                             "gcp-pubsub": "pubsub", "azure-servicebus": "servicebus",
                             "azure-eventhub": "eventhub"}.get(kind)
                    if proto and topic:
                        name = f"queue:{topic}" if proto == "amqp" else topic
                        _recv(scan, proto, name, HEURISTIC, rel, 0, handler, "keda", f"ScaledObject {kind}")
            # CDK: new Queue / Topic / lambda.addEventSource
            if "aws-cdk" in text or "aws_cdk" in text or "Queue(" in text and "lambda" in text.lower():
                for m in re.finditer(r"""(?:queueName|topicName)\s*:\s*['\"]([^'\"]+)['\"]""", text):
                    proto = "sns" if "topicName" in m.group(0) else "sqs"
                    # declaration only; receivers come from addEventSource / addSubscription
                    scan.used.add(proto)
                for m in re.finditer(r"""addEventSource\s*\(\s*new\s+\w*SqsEventSource\s*\(\s*(\w+)""", text):
                    # look up queueName of that variable
                    vm = re.search(rf"""(?:const|let)\s+{re.escape(m.group(1))}\s*=\s*new\s+\w*Queue\s*\([^)]*queueName\s*:\s*['\"]([^'\"]+)""", text)
                    q = vm.group(1) if vm else m.group(1)
                    _recv(scan, "sqs", q, HEURISTIC, rel, 0, handler, "cdk", "SqsEventSource")
                for m in re.finditer(r"""addSubscription\s*\(\s*new\s+\w*LambdaSubscription""", text):
                    tm = re.search(r"""topicName\s*:\s*['\"]([^'\"]+)['\"]""", text)
                    if tm:
                        _recv(scan, "sns", tm.group(1), HEURISTIC, rel, 0, handler, "cdk", "LambdaSubscription")
