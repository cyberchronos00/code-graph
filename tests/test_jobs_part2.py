"""Job queues part 2 (#135): remaining frameworks, project wrappers, and gaps in covered frameworks."""
import json
import sqlite3
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph.config import ConfigError, parse  # noqa: E402
from cg_code_graph.indexer import index_project  # noqa: E402
from cg_code_graph.link import link  # noqa: E402

J, Q = "endpoint:job:", "endpoint:queue:"


def write(root: Path, files: dict) -> Path:
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(body).lstrip("\n") if isinstance(body, str) else body)
    return root


def index(tmp_path, files, name="app"):
    write(tmp_path, files)
    db = tmp_path / f"{name}.db"
    stats = index_project(tmp_path, db, name)
    return db, stats


def edges(db, kind):
    con = sqlite3.connect(db)
    return {(r[0], r[1]): (r[2], json.loads(r[3] or "{}")) for r in con.execute(
        "select src, dst, confidence, attrs from edges where kind=?", (kind,))}


def attrs(db, nid):
    r = sqlite3.connect(db).execute("select attrs from nodes where id=?", (nid,)).fetchone()
    return json.loads(r[0]) if r else None


def sends(db):
    return edges(db, "SENDS_TO")


def recvs(db):
    return edges(db, "RECEIVED_BY") | edges(db, "QUEUE_ROUTES")


PY_PROJ = '[project]\nname = "app"\nversion = "0.1.0"\n'
TS_PROJ = {
    "package.json": '{"name":"app","dependencies":{}}',
    "tsconfig.json": '{"compilerOptions":{"strict":true,"experimentalDecorators":true,"emitDecoratorMetadata":true},"include":["src"]}',
}


def test_huey_task_and_schedule(tmp_path):
    db, st = index(tmp_path, {
        "pyproject.toml": PY_PROJ,
        "tasks.py": '''
            from huey import RedisHuey
            huey = RedisHuey()

            @huey.task()
            def add(a, b):
                return a + b

            @huey.periodic_task(object())
            def beat():
                return 1

            def go():
                add(1, 2)
                add.schedule((1, 2), delay=10)
        ''',
        "other.py": '''
            def add(a, b):
                return a + b
            def go():
                add(1, 2)   # a different add: not the Huey task
        ''',
    })
    rb, st_e = recvs(db), sends(db)
    assert (J + "huey:add", "function:tasks.add") in rb
    assert (J + "huey:beat", "function:tasks.beat") in rb
    assert ("function:tasks.go", J + "huey:add") in st_e
    assert st["jobs"]["huey_sends"] >= 2
    assert ("function:other.go", J + "huey:add") not in st_e


def test_huey_not_detected_without_import(tmp_path):
    db, st = index(tmp_path, {
        "pyproject.toml": PY_PROJ,
        "tasks.py": '''
            def task():
                return 1
            def go():
                task()
        ''',
    })
    assert not any(k.startswith(J + "huey:") for nid in [r[0] for r in sqlite3.connect(db).execute("select id from nodes")] for k in [nid])
    assert not (st.get("jobs") or {}).get("huey_tasks")


def test_arq_enqueue_and_worker_settings(tmp_path):
    db, st = index(tmp_path, {
        "pyproject.toml": PY_PROJ,
            "worker.py": '''
                from arq import cron

                async def add(ctx, a, b):
                    return a + b

                class WorkerSettings:
                    functions = [add]

                async def main(redis):
                    await redis.enqueue_job("add", 1, 2)
                    await redis.enqueue_job(name)
            ''',
    })
    assert (J + "arq:add", "function:worker.add") in recvs(db)
    assert ("function:worker.main", J + "arq:add") in sends(db)
    assert st["jobs"]["arq_sends"] == 1          # the non-literal name is not a send


def test_arq_enqueue_without_arq_import_is_ignored(tmp_path):
    db, _st = index(tmp_path, {
        "pyproject.toml": PY_PROJ,
        "worker.py": '''
            async def main(redis):
                await redis.enqueue_job("add", 1, 2)
        ''',
    })
    assert not any(J + "arq:" in str(k) for k in sends(db))


def test_celery_canvas_signature_queues(tmp_path):
    db, _st = index(tmp_path, {
        "pyproject.toml": PY_PROJ,
        "tasks.py": '''
            from celery import Celery, group, chain, chord
            app = Celery("c")

            @app.task
            def add(x, y):
                return x + y

            @app.task
            def mul(x, y):
                return x * y

            def go():
                group(add.s(1, 2), add.s(3, 4).set(queue="high"))()
                chain(add.s(1, 2), mul.si(4, 5))()
                chord(add.s(1, 2))(mul.s(4))
                add.apply_async(args=[1, 2], queue="low")
                add.s(queue="mid")
        ''',
    })
    st = sends(db)
    assert ("function:tasks.go", J + "celery:tasks.add") in st
    assert ("function:tasks.go", J + "celery:tasks.mul") in st
    assert ("function:tasks.go", Q + "celery/high") in st
    assert ("function:tasks.go", Q + "celery/low") in st
    assert ("function:tasks.go", Q + "celery/mid") in st


def test_graphile_worker(tmp_path):
    files = dict(TS_PROJ)
    files["package.json"] = '{"name":"app","dependencies":{"graphile-worker":"0.16.0"}}'
    files["src/worker.ts"] = '''
        import { run } from "graphile-worker";
        async function sendEmail(payload: unknown) { return payload }
        export const taskList = { send_email: sendEmail };
        export async function start() { await run({ taskList, connectionString: "postgres://x" }); }
    '''
    files["src/api.ts"] = '''
        import { quickAddJob } from "graphile-worker";
        export async function enqueue(runner: { addJob: Function }) {
          await runner.addJob("send_email", { id: 1 });
          await quickAddJob({ connectionString: "x" }, "send_email", { id: 2 });
        }
    '''
    db, st = index(tmp_path, files)
    assert (J + "graphile:send_email", "function:src/worker.ts#sendEmail") in recvs(db)
    assert ("function:src/api.ts#enqueue", J + "graphile:send_email") in sends(db)
    assert st["jobs"]["graphile_sends"] >= 2


def test_graphile_addjob_without_library_ignored(tmp_path):
    files = dict(TS_PROJ)
    files["src/api.ts"] = '''
        export async function enqueue(runner: { addJob: Function }) {
          await runner.addJob("send_email", { id: 1 });
        }
    '''
    db, st = index(tmp_path, files)
    assert not (st.get("jobs") or {}).get("graphile_sends")
    assert not any(J + "graphile:" in dst for _s, dst in sends(db))


def test_agenda_define_and_now(tmp_path):
    files = dict(TS_PROJ)
    files["package.json"] = '{"name":"app","dependencies":{"agenda":"5.0.0"}}'
    files["src/jobs.ts"] = '''
        import Agenda from "agenda";
        const agenda = new Agenda();
        async function sendEmail(job: unknown) { return job }
        agenda.define("send email", sendEmail);
        export async function go() {
          await agenda.now("send email", { id: 1 });
          await agenda.schedule("in 5 minutes", "send email", { id: 1 });
          await agenda.every("1 hour", "send email");
        }
        export async function other(db: { now: Function }) {
          await db.now("send email");   // not Agenda
        }
    '''
    db, st = index(tmp_path, files)
    assert (J + "agenda:send email", "function:src/jobs.ts#sendEmail") in recvs(db)
    assert ("function:src/jobs.ts#go", J + "agenda:send email") in sends(db)
    assert st["jobs"]["agenda_sends"] == 3
    assert ("function:src/jobs.ts#other", J + "agenda:send email") not in sends(db)


def test_bee_queue(tmp_path):
    files = dict(TS_PROJ)
    files["package.json"] = '{"name":"app","dependencies":{"bee-queue":"1.7.1"}}'
    files["src/q.ts"] = '''
        import Queue from "bee-queue";
        const emails = new Queue("emails");
        export async function work() { emails.process(async (job) => job.data); }
        export async function send() { await emails.createJob({ id: 1 }).save(); }
    '''
    db, _st = index(tmp_path, files)
    assert (J + "bee:emails:{name}", "function:src/q.ts#work") in recvs(db)
    assert ("function:src/q.ts#send", J + "bee:emails:{name}") in sends(db)
    assert ("function:src/q.ts#send", Q + "bee/emails") in sends(db)


def test_bee_queue_not_confused_with_bull(tmp_path):
    files = dict(TS_PROJ)
    files["package.json"] = '{"name":"app","dependencies":{"bullmq":"5.0.0"}}'
    files["src/q.ts"] = '''
        import { Queue } from "bullmq";
        const emails = new Queue("emails");
        export async function send() { await emails.add("welcome", { id: 1 }); }
    '''
    db, st = index(tmp_path, files)
    assert (st.get("jobs") or {}).get("bull_sends")
    assert not (st.get("jobs") or {}).get("bee_sends")


def test_apalis_push_and_worker(tmp_path):
    db, _st = index(tmp_path, {
        "Cargo.toml": '[package]\nname="mail"\nversion="0.1.0"\nedition="2021"\n[dependencies]\napalis="0.5"\n',
        "src/main.rs": '''
            struct Email { to: String }
            async fn send_email(job: Email) { let _ = job; }
            async fn boot() {
                let mut storage = MemoryStorage::new();
                storage.push(Email { to: "a".into() }).await;
                let _worker = WorkerBuilder::new("email-worker").backend(storage).build_fn(send_email);
            }
            fn main() {}
        ''',
    })
    assert (J + "apalis:Email", "function:mail::send_email") in recvs(db)
    assert ("function:mail::boot", J + "apalis:Email") in sends(db)


def test_apalis_push_without_apalis_ignored(tmp_path):
    db, st = index(tmp_path, {
        "Cargo.toml": '[package]\nname="mail"\nversion="0.1.0"\nedition="2021"\n',
        "src/main.rs": '''
            struct Email { to: String }
            async fn boot() {
                let mut storage = MemoryStorage::new();
                storage.push(Email { to: "a".into() }).await;
            }
            fn main() {}
        ''',
    })
    assert not (st.get("jobs") or {}).get("apalis_sends")


def test_spring_jms_java_and_kotlin(tmp_path):
    db, _st = index(tmp_path, {
        "src/main/java/shop/Mail.java": '''
            package shop;
            import org.springframework.jms.annotation.JmsListener;
            import org.springframework.jms.core.JmsTemplate;
            public class Mail {
              private final JmsTemplate jmsTemplate;
              public Mail(JmsTemplate jmsTemplate) { this.jmsTemplate = jmsTemplate; }
              @JmsListener(destination = "orders")
              public void onOrder(String body) {}
              public void send() { jmsTemplate.convertAndSend("orders", "hi"); }
              public void send2() { jmsTemplate.send("orders", session -> null); }
            }
        ''',
        "src/main/kotlin/shop/KtMail.kt": '''
            package shop
            import org.springframework.jms.annotation.JmsListener
            import org.springframework.jms.core.JmsTemplate
            class KtMail(private val jmsTemplate: JmsTemplate) {
              @JmsListener(destination = "invoices")
              fun onInvoice(body: String) {}
              fun send() { jmsTemplate.convertAndSend("invoices", "hi") }
            }
        ''',
    })
    rb, st = recvs(db), sends(db)
    assert (J + "jms:orders", "method:shop.Mail.onOrder") in rb
    assert ("method:shop.Mail.send", J + "jms:orders") in st
    assert ("method:shop.Mail.send2", J + "jms:orders") in st
    assert (J + "jms:invoices", "method:shop.KtMail.onInvoice") in rb
    assert ("method:shop.KtMail.send", J + "jms:invoices") in st


def test_jms_listener_without_jms_ignored(tmp_path):
    db, st = index(tmp_path, {
        "src/main/java/shop/Mail.java": '''
            package shop;
            public class Mail {
              public void onOrder(String body) {}
              public void send() { convertAndSend("orders", "hi"); }
            }
        ''',
    })
    assert not (st.get("jobs") or {}).get("jms_sends")


def test_rq_jobrunner_wrapper(tmp_path):
    db, st = index(tmp_path, {
        "pyproject.toml": PY_PROJ,
        "jobs.py": '''
            from rq import Queue
            q = Queue("default")
            def sync_device(x):
                return x
            class JobRunner:
                @classmethod
                def enqueue(cls, instance, func, *args):
                    q.enqueue(func, instance, *args)
            def go(dev):
                JobRunner.enqueue(dev, sync_device)
        ''',
    })
    assert ("function:jobs.go", J + "rq:jobs.sync_device") in sends(db)
    assert st["jobs"]["wrapper_sends"] >= 1


def test_dramatiq_actor_held_on_attribute(tmp_path):
    db, st = index(tmp_path, {
        "pyproject.toml": PY_PROJ,
        "actors.py": '''
            import dramatiq
            @dramatiq.actor
            def sync_objects():
                return 1
            class Provider:
                sync_objects_task = sync_objects
                def run(self):
                    self.sync_objects_task.send()
                    self.sync_objects_task.send_with_options(args=())
                def other(self):
                    self.not_an_actor.send()
        ''',
    })
    st_e = sends(db)
    assert ("method:actors.Provider.run", J + "dramatiq:sync_objects") in st_e
    assert st["jobs"]["dramatiq_attr_sends"] == 2
    assert not any(k[0] == "method:actors.Provider.other" for k in st_e)


def test_onjob_decorator_and_queue_call(tmp_path):
    files = dict(TS_PROJ)
    files["src/jobs.ts"] = '''
        export enum JobName { Thumb = "thumb" }
        export enum QueueName { Thumb = "thumbnails" }
    '''
    files["src/handler.ts"] = '''
        import { JobName, QueueName } from "./jobs";
        function OnJob(_x: unknown) { return (_t: unknown, _k: string, _d: unknown) => {} }
        export class Handler {
          @OnJob({ name: JobName.Thumb, queue: QueueName.Thumb })
          async handleThumb() { return 1 }
        }
    '''
    files["src/svc.ts"] = '''
        import { JobName } from "./jobs";
        export class Svc {
          constructor(private jobRepository: { queue: (x: unknown) => Promise<void> }) {}
          async run() { await this.jobRepository.queue({ name: JobName.Thumb }); }
        }
    '''
    db, _st = index(tmp_path, files)
    assert (J + "bull:thumbnails:thumb", "method:src/handler.ts#Handler.handleThumb") in recvs(db)
    assert ("method:src/svc.ts#Svc.run", J + "bull:thumbnails:thumb") in sends(db)


def test_basetask_schedule_by_class_name(tmp_path):
    files = dict(TS_PROJ)
    files["package.json"] = '{"name":"app","dependencies":{"bull":"4.12.0"}}'
    files["src/base.ts"] = '''
        import Queue from "bull";
        const tasks = new Queue("tasks");
        export function taskQueue() { return tasks }
        export class BaseTask {
          schedule() { return taskQueue().add({ name: this.constructor.name }) }
          async process() {}
        }
    '''
    files["src/email.ts"] = '''
        import { BaseTask } from "./base";
        export class EmailTask extends BaseTask {
          async process() { return 1 }
        }
    '''
    files["src/api.ts"] = '''
        import { EmailTask } from "./email";
        export function go() { new EmailTask().schedule() }
    '''
    db, _st = index(tmp_path, files)
    assert (J + "bull:tasks:EmailTask", "method:src/email.ts#EmailTask.process") in recvs(db)
    assert ("function:src/api.ts#go", J + "bull:tasks:EmailTask") in sends(db)


def test_cg_yaml_wrapper_rules(tmp_path):
    db, st = index(tmp_path, {
        "pyproject.toml": PY_PROJ,
        ".cg.yaml": "version: 1\njobs:\n  wrappers:\n    - {call: Jobs.enqueue, framework: rq, arg: 0}\n",
        "jobs.py": '''
            from rq import Queue
            q = Queue("default")
            def sync_device(x):
                return x
            class Jobs:
                @staticmethod
                def enqueue(func):
                    return func
            def go():
                Jobs.enqueue(sync_device)
        ''',
    })
    assert ("function:jobs.go", J + "rq:jobs.sync_device") in sends(db) or st["jobs"].get("cfg_wrapper_sends")


def test_config_jobs_wrappers_validated():
    parse({"version": 1, "jobs": {"wrappers": [{"call": "JobRunner.enqueue", "framework": "rq", "arg": 1}]}})
    with pytest.raises(ConfigError):
        parse({"version": 1, "jobs": {"wrappers": [{"framework": "rq"}]}})


def test_nest_producer_without_local_processor_links(tmp_path):
    prod, wrk = tmp_path / "api", tmp_path / "wrk"
    prod.mkdir(); wrk.mkdir()
    write(prod, {
        "package.json": '{"name":"api","dependencies":{"@nestjs/bullmq":"10.0.0","@nestjs/common":"10.0.0","bullmq":"5.0.0"}}',
        "tsconfig.json": '{"compilerOptions":{"experimentalDecorators":true,"emitDecoratorMetadata":true},"include":["src"]}',
        "src/svc.ts": '''
            import { InjectQueue } from "@nestjs/bullmq";
            import { Queue } from "bullmq";
            export class AudioService {
              constructor(@InjectQueue("audio") private audioQueue: Queue) {}
              async go() { await this.audioQueue.add("transcode", { id: 1 }); }
            }
        ''',
    })
    write(wrk, {
        "package.json": '{"name":"wrk","dependencies":{"@nestjs/bullmq":"10.0.0","@nestjs/common":"10.0.0"}}',
        "tsconfig.json": '{"compilerOptions":{"experimentalDecorators":true,"emitDecoratorMetadata":true},"include":["src"]}',
        "src/proc.ts": '''
            import { Processor, WorkerHost } from "@nestjs/bullmq";
            @Processor("audio")
            export class AudioConsumer extends WorkerHost {
              async process(job: { name: string }) { return job.name }
            }
        ''',
    })
    pdb, pst = tmp_path / "api.db", index_project(prod, tmp_path / "api.db", "api")
    wdb = tmp_path / "wrk.db"
    index_project(wrk, wdb, "wrk")
    assert ("method:src/svc.ts#AudioService.go", J + "bull:audio:transcode") in sends(pdb)
    assert pst["jobs"]["bull_sends"] >= 1
    link(str(wdb), str(pdb), str(tmp_path / "link.db"), backend_name="wrk", frontend_name="api")
    me = edges(tmp_path / "link.db", "MATCHES_ENDPOINT")
    assert (J + "bull:audio:transcode", J + "bull:audio:{name}") in me


def _laravel_base():
    return {
        "composer.json": '{"name":"acme/app","require":{"php":"^8.2","laravel/framework":"^11.0","laravel/horizon":"^5.0"},"autoload":{"psr-4":{"App\\\\":"app/"}}}',
        "artisan": "#!/usr/bin/env php\n",
        ".env.example": "MAIL_QUEUE=mail\n",
        "config/queue.php": '<?php\nreturn ["mail" => "mailq"];\n',
        "app/Jobs/ProcessPodcast.php": '''
            <?php
            namespace App\\Jobs;
            use Illuminate\\Contracts\\Queue\\ShouldQueue;
            class ProcessPodcast implements ShouldQueue {
              public function __construct() { $this->onQueue(config("queue.mail")); }
              public function handle(): void {}
            }
        ''',
        "app/Jobs/SendDigest.php": '''
            <?php
            namespace App\\Jobs;
            use Illuminate\\Contracts\\Queue\\ShouldQueue;
            class SendDigest implements ShouldQueue { public function handle(): void {} }
        ''',
    }


def test_laravel_push_connection_config_and_horizon_environments(tmp_path):
    files = _laravel_base()
    files["config/horizon.php"] = '''
        <?php
        return [
          "defaults" => [
            "supervisor-1" => ["connection" => "redis", "queue" => ["podcasts", "default"]],
          ],
          "environments" => [
            "production" => [
              "supervisor-1" => ["queue" => ["high", "default"]],
            ],
          ],
        ];
    '''
    files["app/Http/Controllers/C.php"] = '''
        <?php
        namespace App\\Http\\Controllers;
        use App\\Jobs\\ProcessPodcast;
        use App\\Jobs\\SendDigest;
        use Illuminate\\Support\\Facades\\Queue;
        class C {
          public function store() {
            Queue::push(new ProcessPodcast());
            Queue::pushOn("mail", new SendDigest());
            SendDigest::dispatch()->onQueue(env("MAIL_QUEUE", "mail"))->onConnection("redis");
          }
        }
    '''
    db, st = index(tmp_path, files)
    rb, st_e = recvs(db), sends(db)
    assert (Q + "laravel/mailq", "method:App\\Jobs\\ProcessPodcast::handle") in rb     # config('queue.mail')
    store = "method:App\\Http\\Controllers\\C::store"
    assert (store, J + "laravel:App\\Jobs\\ProcessPodcast") in st_e                  # Queue::push
    assert (store, J + "laravel:App\\Jobs\\SendDigest") in st_e                     # Queue::pushOn
    assert (store, Q + "laravel/mail") in st_e
    assert st_e[(store, Q + "laravel/mail")][1].get("connection") == "redis" or any(
        a.get("connection") == "redis" for (_s, d), (_c, a) in st_e.items() if d.startswith(Q + "laravel/"))
    consumers = attrs(db, Q + "laravel/high")
    assert consumers and consumers.get("consumers") == ["horizon:supervisor-1"]
    podcasts = attrs(db, Q + "laravel/podcasts")
    assert not podcasts or not podcasts.get("consumers")                           # environments override defaults
    assert st["jobs"]["horizon_supervisors"] >= 1


def test_laravel_queue_push_without_queue_facade_not_emitted(tmp_path):
    files = _laravel_base()
    files["app/Http/Controllers/C.php"] = '''
        <?php
        namespace App\\Http\\Controllers;
        class C {
          public function store() {
            $q = new \\ArrayObject();
            $q->push(1);   // not Queue::push
          }
        }
    '''
    db, st = index(tmp_path, files)
    assert not (st.get("jobs") or {}).get("laravel_sends")


def test_messenger_as_message_stamp_and_yaml_handler(tmp_path):
    db, _st = index(tmp_path, {
        "composer.json": '{"name":"acme/s","require":{"php":">=8.2","symfony/framework-bundle":"^7.1","symfony/messenger":"^7.1"},"autoload":{"psr-4":{"App\\\\":"src/"}}}',
        "src/Message/SendInvoice.php": '''
            <?php
            namespace App\\Message;
            use Symfony\\Component\\Messenger\\Attribute\\AsMessage;
            #[AsMessage("async")]
            class SendInvoice {}
        ''',
        "src/Message/Resize.php": "<?php\nnamespace App\\Message;\nclass Resize {}\n",
        "src/Handler/InvoiceHandler.php": '''
            <?php
            namespace App\\Handler;
            use App\\Message\\SendInvoice;
            use Symfony\\Component\\Messenger\\Attribute\\AsMessageHandler;
            #[AsMessageHandler]
            class InvoiceHandler { public function __invoke(SendInvoice $m): void {} }
        ''',
        "src/Handler/ResizeHandler.php": '''
            <?php
            namespace App\\Handler;
            use App\\Message\\Resize;
            class ResizeHandler { public function __invoke(Resize $m): void {} }
        ''',
        "src/Controller/C.php": '''
            <?php
            namespace App\\Controller;
            use App\\Message\\SendInvoice;
            use Symfony\\Component\\Messenger\\MessageBusInterface;
            use Symfony\\Component\\Messenger\\Stamp\\TransportNamesStamp;
            class C {
              public function __construct(private MessageBusInterface $bus) {}
              public function create() {
                $this->bus->dispatch(new SendInvoice(), [new TransportNamesStamp(["async"])]);
              }
            }
        ''',
        "config/services.yaml": '''
            services:
                App\\Handler\\ResizeHandler:
                    tags:
                        - { name: messenger.message_handler, handles: App\\Message\\Resize }
        ''',
        "config/packages/messenger.yaml": '''
            framework:
                messenger:
                    transports:
                        async: "sync://"
                    routing: {}
        ''',
    })
    rb, st = recvs(db), sends(db)
    assert (J + "messenger:App\\Message\\SendInvoice", "method:App\\Handler\\InvoiceHandler::__invoke") in rb
    assert (Q + "messenger/async", "method:App\\Handler\\InvoiceHandler::__invoke") in rb   # #[AsMessage]
    assert (J + "messenger:App\\Message\\Resize", "method:App\\Handler\\ResizeHandler::__invoke") in rb  # services.yaml
    create = "method:App\\Controller\\C::create"
    assert (create, J + "messenger:App\\Message\\SendInvoice") in st
    assert (create, Q + "messenger/async") in st                                          # TransportNamesStamp
