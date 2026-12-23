"""#114 remaining: inter-procedural client options, class-validator DTOs, extra config formats,
compose files outside the indexed root, HTTP nodes in viz / plans."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph.core.store import GraphStore  # noqa: E402
from cg_code_graph.indexer import index_project  # noqa: E402
from cg_code_graph.plans import NEW_NODE_KINDS, resolves_as_symbol  # noqa: E402
from cg_code_graph.query import impact, resolve_targets  # noqa: E402
from cg_code_graph.viz import graph as G  # noqa: E402

FX = ROOT / "tests" / "external_fixture"


def ext(st):
    return {r["id"]: json.loads(r["attrs"] or "{}") for r in st.q("SELECT id, attrs FROM nodes WHERE kind='external'")}


def ct(st):
    return {(r["src"], r["dst"]) for r in st.q("SELECT src, dst FROM edges WHERE kind='CONNECTS_TO'")}


def test_ts_options_return_caller_and_class_validator(tmp_path):
    db = tmp_path / "opts.db"
    index_project(FX / "ts-options", db, "opts")
    st = GraphStore(db)
    e, edges = ext(st), ct(st)
    redis = next(i for i in e if i.startswith("external:redis:"))
    smtp = next(i for i in e if i.startswith("external:smtp:"))
    assert "redis.opts.example" in redis
    assert "smtp.opts.example" in smtp
    cache_src = [s for s, d in edges if d == redis]
    mail_src = [s for s, d in edges if d == smtp]
    assert any("cache" in s for s in cache_src), cache_src
    assert any("fromDto" in s or "from-dto" in s for s in cache_src), cache_src
    assert any("transport" in s or "mailer" in s or "mail" in s for s in mail_src), mail_src
    reads = {(r["src"], r["dst"]) for r in st.q("SELECT src, dst FROM edges WHERE kind='READS_ENV'")}
    assert any(d == "env:REDIS_HOST" for _, d in reads)


def test_config_formats_spring_rails_helm_tf_python(tmp_path):
    db = tmp_path / "cfg.db"
    index_project(FX / "config-formats", db, "cfg")
    st = GraphStore(db)
    e = ext(st)
    assert any(i.startswith("external:redis:") and "redis.spring.example" in i for i in e), e
    assert any(i.startswith("external:smtp:") and "smtp.spring.example" in i for i in e), e
    assert any(i.startswith("external:postgres:") and "db.rails.example" in i for i in e), e
    assert any(i.startswith("external:postgres:") and "db.helm.example" in i for i in e), e
    assert any(i.startswith("external:redis:") and "redis.helm.example" in i for i in e), e
    assert any(i.startswith("external:postgres:") and "db.tf.example" in i for i in e), e
    assert any(i.startswith("external:s3:") and "shop-assets-tf" in i for i in e), e
    assert any(i.startswith("external:redis:") and "redis.cache.example" in i for i in e), e
    raw = db.read_bytes()
    assert b"tf-fixture-pw" not in raw


def test_compose_outside_indexed_root(tmp_path):
    db = tmp_path / "compose.db"
    index_project(FX / "compose-parent" / "app", db, "compose-app")
    st = GraphStore(db)
    e = ext(st)
    assert "external:postgres:db:5432" in e, e
    assert e["external:postgres:db:5432"]["address_source"] == "compose"
    assert "external:redis:redis:6379" in e, e


def test_http_nodes_viz_and_plan_targets(tmp_path):
    db = tmp_path / "https.db"
    index_project(FX / "https-client", db, "https-client")
    st = GraphStore(db)
    gh = "external:https:api.github.com:443"
    assert gh in ext(st)
    g = G.build(st, "impact", [gh])
    ids = {n["id"] for n in g["nodes"]}
    assert gh in ids
    grp = {n["id"]: n["group"] for n in g["nodes"]}
    assert grp[gh] == "external:https"
    assert resolve_targets(st, gh) == [gh]
    assert resolves_as_symbol(st, gh)
    assert "external" in NEW_NODE_KINDS
    callers = {c["name"] for c in impact(st, gh)["callers"]}
    assert "notifyGithub" in callers
