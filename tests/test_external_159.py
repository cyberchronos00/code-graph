"""External DBs / caches / search leftovers (#159): sibling Prisma, Redis prefix FPs and helper keys,
Elasticsearch builders / aliases, and remaining ORM attach edges."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph.core.store import GraphStore  # noqa: E402
from cg_code_graph.external import (  # noqa: E402
    _ok_es_index, _ok_redis_prefix, _prefix_of, scan_redis_es_resources,
)
from cg_code_graph.indexer import index_project  # noqa: E402
from cg_code_graph.plugins.tsweb.data import prisma_files  # noqa: E402

FX = ROOT / "tests" / "external_fixture"


def ext(st):
    return {r["id"]: json.loads(r["attrs"]) for r in st.q("SELECT id, attrs FROM nodes WHERE kind='external'")}


def edges(st, kind):
    return {(r["src"], r["dst"]) for r in st.q("SELECT src, dst FROM edges WHERE kind=?", (kind,))}


def _write(p: Path, text: str):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


# ---- Redis prefix filters
def test_ok_redis_prefix_rejects_short_and_generic_namespaces():
    assert _ok_redis_prefix("cache:user:")
    assert _ok_redis_prefix("login:block:ip:")
    assert _ok_redis_prefix("website:")
    assert _ok_redis_prefix("sess:")
    assert _ok_redis_prefix("shop:", bare=True)
    assert _ok_redis_prefix("bbrs", bare=True)
    assert not _ok_redis_prefix("id:")
    assert not _ok_redis_prefix("cd:")
    assert not _ok_redis_prefix("email:")
    assert not _ok_redis_prefix("saleor")          # bare product-name token without KEY_PREFIX
    assert not _ok_redis_prefix("bbrs")            # bare only via KEY_PREFIX
    assert _prefix_of('"cache:user:" + str(uid)') == "cache:user:"
    assert _prefix_of('"cache:user:{}".format(uid)') == "cache:user:"
    assert _prefix_of('f"sess:{uid}"') == "sess:"
    assert _ok_es_index("shop_products")
    assert not _ok_es_index("data")


def test_redis_loose_mention_and_generic_keys_are_not_prefixes(tmp_path):
    _write(tmp_path / "notes.py",
           "# redis is mentioned here\n"
           "LABEL = 'email:'\n"
           "FIELD = 'id:'\n"
           "KIND = 'cd:'\n"
           "PRODUCT = 'saleor'\n")
    _write(tmp_path / "mail.py",
           "def send(addr):\n"
           "    subject = f'email:{addr}'\n"
           "    return subject\n")
    found = scan_redis_es_resources(tmp_path)
    assert found["key_prefixes"] == []


def test_redis_helper_keys_concat_format_and_variable(tmp_path):
    _write(tmp_path / "keys.py",
           "import redis\n"
           "r = redis.from_url('redis://cache.internal:6379/0')\n"
           "\n"
           "def make_key(uid):\n"
           "    return 'cache:user:' + str(uid)\n"
           "\n"
           "def sess_key(uid):\n"
           "    return 'sess:{}'.format(uid)\n"
           "\n"
           "def block_key(ip):\n"
           "    return f'login:block:ip:{ip}'\n"
           "\n"
           "def load(uid):\n"
           "    k = make_key(uid)\n"
           "    return r.get(k)\n"
           "\n"
           "def load_sess(uid):\n"
           "    return r.get(sess_key(uid))\n"
           "\n"
           "def block(ip):\n"
           "    return r.set(block_key(ip), 1)\n")
    found = scan_redis_es_resources(tmp_path)
    assert {"cache:user:", "sess:", "login:block:ip:"} <= set(found["key_prefixes"])
    assert "email:" not in found["key_prefixes"]
    assert "id:" not in found["key_prefixes"]


def test_existing_shop_py_prefixes_still_found():
    found = scan_redis_es_resources(FX / "shop-py")
    assert {"cache:user:", "login:block:ip:", "sess:", "shop:"} <= set(found["key_prefixes"])
    assert "shop_products" in found["indices"]


def test_existing_shop_worker_order_prefix():
    found = scan_redis_es_resources(FX / "shop-worker")
    assert "order:" in found["key_prefixes"]


# ---- Elasticsearch builders / aliases / index: properties
def test_es_index_property_alias_and_builder(tmp_path):
    _write(tmp_path / "search.ts",
           "import { Client } from '@elastic/elasticsearch'\n"
           "const es = new Client({ node: process.env.ELASTICSEARCH_URL })\n"
           "const INDEX = 'catalog_items'\n"
           "export async function findAll() {\n"
           "  return es.search({ index: 'catalog_items', query: { match_all: {} } })\n"
           "}\n"
           "export async function viaAlias() {\n"
           "  return es.search({ index: 'catalog_read', query: { match_all: {} } })\n"
           "}\n")
    _write(tmp_path / "search.py",
           "from elasticsearch import Elasticsearch\n"
           "es = Elasticsearch('http://elastic.internal:9200')\n"
           "INDEX_NAME = 'shop_products'\n"
           "def go():\n"
           "    es.search(index=INDEX_NAME, query={'match_all': {}})\n"
           "    es.indices.put_alias(index='shop_products', name='shop_read')\n")
    _write(tmp_path / "Search.java",
           "import org.elasticsearch.client.RestHighLevelClient;\n"
           "class Search {\n"
           "  void q(RestHighLevelClient es) {\n"
           "    es.search(new SearchRequest().indices(\"warehouse_stock\"), RequestOptions.DEFAULT);\n"
           "  }\n"
           "}\n")
    _write(tmp_path / "search.go",
           "package search\n"
           "import \"github.com/elastic/go-elasticsearch/v8\"\n"
           "func Find(es *elasticsearch.Client) {\n"
           "  es.Search(es.Search.WithIndex(\"orders_v2\"))\n"
           "}\n")
    found = scan_redis_es_resources(tmp_path)
    assert {"catalog_items", "catalog_read", "shop_products", "warehouse_stock", "orders_v2"} <= set(found["indices"])
    # unrelated short kwargs stay out
    _write(tmp_path / "other.ts",
           "import { Client } from '@elastic/elasticsearch'\n"
           "const es = new Client({ node: 'http://elastic.internal:9200' })\n"
           "es.search({ index: 'data', size: 10 })\n")
    found2 = scan_redis_es_resources(tmp_path)
    assert "data" not in found2["indices"]


# ---- Sibling / workspace Prisma
def test_prisma_files_finds_workspace_sibling(tmp_path):
    mono = tmp_path / "mono"
    _write(mono / "package.json", json.dumps({"private": True, "workspaces": ["apps/*", "packages/*"]}))
    _write(mono / "packages" / "db" / "package.json", json.dumps({"name": "@shop/db"}))
    _write(mono / "packages" / "db" / "prisma" / "schema.prisma",
           'datasource db {\n  provider = "postgresql"\n  url = env("DATABASE_URL")\n}\n'
           "model Order {\n  id Int @id\n}\n")
    web = mono / "apps" / "web"
    _write(web / "package.json", json.dumps({
        "name": "@shop/web",
        "dependencies": {"@prisma/client": "^5.0.0", "@shop/db": "workspace:*"},
    }))
    _write(web / "tsconfig.json", "{}")
    files = prisma_files(web)
    assert any(p.name == "schema.prisma" and "packages" in p.parts for p in files)


def test_prisma_files_relative_schema_hint(tmp_path):
    app = tmp_path / "app"
    _write(app / "package.json", json.dumps({
        "name": "web",
        "prisma": {"schema": "../prisma/schema.prisma"},
        "dependencies": {"@prisma/client": "^5.0.0"},
    }))
    _write(tmp_path / "prisma" / "schema.prisma",
           'datasource db {\n  provider = "postgresql"\n  url = env("DATABASE_URL")\n}\n'
           "model User {\n  id Int @id\n}\n")
    files = prisma_files(app)
    assert any(p.resolve() == (tmp_path / "prisma" / "schema.prisma").resolve() for p in files)


def test_prisma_schema_outside_repo_bound_is_ignored(tmp_path):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    app = repo / "app"
    _write(app / "package.json", json.dumps({
        "name": "web",
        "prisma": {"schema": "../../outside/schema.prisma"},
        "dependencies": {"@prisma/client": "^5.0.0"},
    }))
    _write(tmp_path / "outside" / "schema.prisma",
           'datasource db {\n  provider = "postgresql"\n  url = env("DATABASE_URL")\n}\n')
    files = prisma_files(app)
    assert not any("outside" in p.parts for p in files)


def test_sibling_prisma_datasource_wires_when_app_is_indexed(tmp_path):
    mono = tmp_path / "mono"
    _write(mono / "package.json", json.dumps({"private": True, "workspaces": ["apps/*", "packages/*"]}))
    _write(mono / "pnpm-workspace.yaml", "packages:\n  - 'apps/*'\n  - 'packages/*'\n")
    _write(mono / "packages" / "db" / "package.json", json.dumps({"name": "@shop/db"}))
    _write(mono / "packages" / "db" / "prisma" / "schema.prisma",
           'datasource db {\n  provider = "postgresql"\n  url = env("DATABASE_URL")\n}\n\n'
           'model Order {\n  id Int @id\n  total Int\n  @@map("orders")\n}\n')
    web = mono / "apps" / "web"
    _write(web / "package.json", json.dumps({
        "name": "@shop/web",
        "dependencies": {"express": "^4.19.0", "@prisma/client": "^5.0.0", "@shop/db": "workspace:*"},
    }))
    _write(web / "tsconfig.json", "{}")
    _write(web / ".env.example", "DATABASE_URL=postgres://shop:pw@pg.internal:5432/shop?sslmode=require\n")
    _write(web / "src" / "server.ts",
           "import { PrismaClient } from '@prisma/client'\n"
           "const prisma = new PrismaClient()\n"
           "export function listOrders() { return prisma.order.findMany() }\n")
    db = tmp_path / "sib.db"
    index_project(web, db, "web")
    st = GraphStore(db)
    e = ext(st)
    assert "external:postgres:pg.internal:5432" in e
    sysof = {r["id"]: json.loads(r["attrs"] or "{}").get("system")
             for r in st.q("SELECT id, attrs FROM nodes WHERE kind='table'")}
    assert sysof.get("table:orders") == "external:postgres:pg.internal:5432"
    assert ("table:orders", "external:postgres:pg.internal:5432") in edges(st, "CONNECTS_TO")


# ---- ORM attach: Sequelize, Mongoose, SQLAlchemy, Django, MikroORM
def test_sequelize_tables_attach(tmp_path):
    p = tmp_path / "seq"
    _write(p / "package.json", json.dumps({"dependencies": {"express": "^4.19.0", "sequelize": "^6.0.0", "pg": "^8.0.0", "sequelize-typescript": "^2.0.0"}}))
    _write(p / "tsconfig.json", json.dumps({"compilerOptions": {"experimentalDecorators": True}}))
    _write(p / "src" / "db.ts",
           "import express from 'express'\n"
           "import { Sequelize } from 'sequelize'\n"
           "export const app = express()\n"
           "export const sequelize = new Sequelize('postgres://shop@pg.internal:5432/shop')\n")
    _write(p / "src" / "order.ts",
           "import { Table, Column, Model } from 'sequelize-typescript'\n"
           "@Table({ tableName: 'orders' })\n"
           "export class Order extends Model {\n"
           "  @Column total: number\n"
           "}\n")
    db = tmp_path / "seq.db"
    index_project(p, db, "seq")
    st = GraphStore(db)
    e = ext(st)
    assert any(i.startswith("external:postgres:") for i in e)
    rows = list(st.q("SELECT id, attrs FROM nodes WHERE kind='table'"))
    attached = [r for r in rows if json.loads(r["attrs"] or "{}").get("system")]
    assert attached, rows
    assert any(json.loads(r["attrs"]).get("orm") in ("Table", "sequelize") or r["id"] == "table:orders" for r in attached)


def test_mongoose_collections_attach(tmp_path):
    p = tmp_path / "mongo"
    _write(p / "package.json", json.dumps({"dependencies": {"express": "^4.19.0", "mongoose": "^8.0.0", "@nestjs/mongoose": "^10.0.0"}}))
    _write(p / "tsconfig.json", json.dumps({"compilerOptions": {"experimentalDecorators": True}}))
    _write(p / "src" / "db.ts",
           "import express from 'express'\n"
           "import mongoose from 'mongoose'\n"
           "export const app = express()\n"
           "export async function connect() {\n"
           "  await mongoose.connect(process.env.MONGO_URL || 'mongodb://mongo.internal:27017/shop')\n"
           "}\n")
    _write(p / "src" / "cat.ts",
           "import { Schema } from '@nestjs/mongoose'\n"
           "@Schema({ collection: 'cats' })\n"
           "export class Cat {\n"
           "  name: string\n"
           "}\n")
    _write(p / ".env.example", "MONGO_URL=mongodb://mongo.internal:27017/shop\n")
    db = tmp_path / "mongo.db"
    index_project(p, db, "mongo")
    st = GraphStore(db)
    e = ext(st)
    mongo = [i for i in e if i.startswith("external:mongodb:")]
    assert mongo, e
    sysof = {r["id"]: json.loads(r["attrs"] or "{}") for r in st.q("SELECT id, attrs FROM nodes WHERE kind='table'")}
    cats = sysof.get("table:cats") or {}
    assert cats.get("system", "").startswith("external:mongodb:")


def test_sqlalchemy_create_engine(tmp_path):
    p = tmp_path / "sa"
    _write(p / "db.py",
           "from sqlalchemy import create_engine\n"
           "engine = create_engine('postgresql+psycopg://shop@pg.internal:5432/shop')\n")
    db = tmp_path / "sa.db"
    index_project(p, db, "sa")
    e = ext(GraphStore(db))
    assert "external:postgres:pg.internal:5432" in e
    assert e["external:postgres:pg.internal:5432"].get("library") == "sqlalchemy"


def test_django_tables_attach_to_databases(tmp_path):
    p = tmp_path / "dj"
    _write(p / "manage.py", "#!/usr/bin/env python\n")
    _write(p / "shop" / "__init__.py", "")
    _write(p / "shop" / "settings.py",
           "DATABASES = {\n"
           "  'default': {\n"
           "    'ENGINE': 'django.db.backends.postgresql',\n"
           "    'NAME': 'shop',\n"
           "    'HOST': 'pg.internal',\n"
           "    'PORT': '5432',\n"
           "  }\n"
           "}\n")
    _write(p / "shop" / "models.py",
           "from django.db import models\n"
           "class Order(models.Model):\n"
           "    total = models.IntegerField()\n"
           "    class Meta:\n"
           "        db_table = 'orders'\n")
    db = tmp_path / "dj.db"
    index_project(p, db, "dj")
    st = GraphStore(db)
    e = ext(st)
    assert "external:postgres:pg.internal:5432" in e
    attrs = {r["id"]: json.loads(r["attrs"] or "{}") for r in st.q("SELECT id, attrs FROM nodes WHERE kind='table'")}
    assert attrs.get("table:orders", {}).get("orm") == "django"
    assert attrs["table:orders"].get("system") == "external:postgres:pg.internal:5432"
    assert ("table:orders", "external:postgres:pg.internal:5432") in edges(st, "CONNECTS_TO")


def test_mikroorm_config_and_entity_attach(tmp_path):
    p = tmp_path / "mikro"
    _write(p / "package.json", json.dumps({"dependencies": {"express": "^4.19.0", "@mikro-orm/core": "^6.0.0", "@mikro-orm/postgresql": "^6.0.0"}}))
    _write(p / "tsconfig.json", json.dumps({"compilerOptions": {"experimentalDecorators": True}}))
    _write(p / "mikro-orm.config.ts",
           "import { defineConfig } from '@mikro-orm/postgresql'\n"
           "export default defineConfig({\n"
           "  type: 'postgresql',\n"
           "  clientUrl: process.env.DATABASE_URL,\n"
           "})\n")
    _write(p / ".env.example", "DATABASE_URL=postgres://shop@pg.internal:5432/shop\n")
    _write(p / "src" / "server.ts", "import express from 'express'\nexport const app = express()\n")
    _write(p / "src" / "order.entity.ts",
           "import { Entity, PrimaryKey, Property } from '@mikro-orm/core'\n"
           "@Entity({ tableName: 'orders' })\n"
           "export class Order {\n"
           "  @PrimaryKey() id: number\n"
           "  @Property() total: number\n"
           "}\n")
    db = tmp_path / "mikro.db"
    index_project(p, db, "mikro")
    st = GraphStore(db)
    e = ext(st)
    pg = [i for i in e if i.startswith("external:postgres:")]
    assert pg, e
    attrs = {r["id"]: json.loads(r["attrs"] or "{}") for r in st.q("SELECT id, attrs FROM nodes WHERE kind='table'")}
    assert attrs.get("table:orders", {}).get("system") in pg or any(
        (attrs.get(t) or {}).get("system") in pg for t in attrs)
