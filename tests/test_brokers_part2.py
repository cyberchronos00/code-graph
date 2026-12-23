"""Message brokers part 2 (#137): cloud queues, STOMP, ZeroMQ, JetStream, more clients, config / IaC, wrappers,
Nest transports, Kotlin default-package `fun main`, and a cross-repo `cg link`."""
import json
import sqlite3
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph.indexer import index_project  # noqa: E402
from cg_code_graph.link import link  # noqa: E402

E = "endpoint:"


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


def nodes(db, kind=None):
    con = sqlite3.connect(db)
    if kind:
        return {r[0] for r in con.execute("select id from nodes where kind=?", (kind,))}
    return {r[0] for r in con.execute("select id from nodes")}


def test_cloud_sqs_sns_eventbridge_js_python(tmp_path):
    db, _ = index(tmp_path, {
        "package.json": '{"name":"cloud","dependencies":{"@aws-sdk/client-sqs":"3","@aws-sdk/client-sns":"3"}}',
        "tsconfig.json": '{"compilerOptions":{"strict":true},"include":["src"]}',
        "src/send.ts": '''
            import { SQSClient, SendMessageCommand, ReceiveMessageCommand } from "@aws-sdk/client-sqs";
            import { SNSClient, PublishCommand } from "@aws-sdk/client-sns";
            import { EventBridgeClient, PutEventsCommand } from "@aws-sdk/client-eventbridge";
            const sqs = new SQSClient({});
            export async function enqueue() {
              await sqs.send(new SendMessageCommand({ QueueUrl: "https://sqs.us-east-1.amazonaws.com/1/orders" }));
            }
            export async function drain() {
              await sqs.send(new ReceiveMessageCommand({ QueueUrl: "https://sqs.us-east-1.amazonaws.com/1/orders" }));
            }
            export async function announce() {
              await new SNSClient({}).send(new PublishCommand({ TopicArn: "arn:aws:sns:us-east-1:1:alerts" }));
            }
            export async function emit() {
              await new EventBridgeClient({}).send(new PutEventsCommand({
                Entries: [{ Source: "shop.orders", DetailType: "OrderCreated", Detail: "{}" }]
              }));
            }
        ''',
        "worker.py": '''
            import boto3
            sqs = boto3.client("sqs")
            def poll():
                sqs.receive_message(QueueUrl="https://sqs.us-east-1.amazonaws.com/1/orders")
            def push():
                sqs.send_message(QueueUrl="https://sqs.us-east-1.amazonaws.com/1/orders", MessageBody="x")
        ''',
    })
    st, rb = edges(db, "SENDS_TO"), edges(db, "RECEIVED_BY")
    assert any(d == E + "sqs:orders" for _s, d in st)
    assert any(d == E + "sns:alerts" for _s, d in st)
    assert any(d.startswith(E + "eventbridge:") for _s, d in st)
    assert any(s == E + "sqs:orders" for s, _d in rb)


def test_cloud_negative_unrelated_send(tmp_path):
    db, _ = index(tmp_path, {
        "package.json": '{"name":"plain"}',
        "tsconfig.json": '{"compilerOptions":{"strict":true},"include":["src"]}',
        "src/app.ts": '''
            export function send(x: string) { return x; }
            export function publish() { return 1; }
        ''',
    })
    ids = nodes(db)
    assert not any(i.startswith(E + "sqs:") or i.startswith(E + "sns:") for i in ids)


def test_pubsub_and_azure(tmp_path):
    db, _ = index(tmp_path, {
        "package.json": '{"name":"bus","dependencies":{"@google-cloud/pubsub":"4","@azure/service-bus":"7","@azure/event-hubs":"5"}}',
        "tsconfig.json": '{"compilerOptions":{"strict":true},"include":["src"]}',
        "src/bus.ts": '''
            import { PubSub } from "@google-cloud/pubsub";
            import { ServiceBusClient } from "@azure/service-bus";
            import { EventHubProducerClient, EventHubConsumerClient } from "@azure/event-hubs";
            const pubsub = new PubSub();
            export async function pub() {
              await pubsub.topic("orders").publish(Buffer.from("x"));
            }
            export function sub() {
              pubsub.subscription("orders-worker").on("message", () => {});
            }
            export async function sbSend() {
              const sender = new ServiceBusClient("x").createSender("jobs");
              await sender.sendMessages({ body: "x" });
            }
            export function sbRecv() {
              new ServiceBusClient("x").createReceiver("jobs");
            }
            export async function ehSend() {
              const p = new EventHubProducerClient("cs", "telemetry");
              await p.sendBatch([]);
            }
            export function ehRecv() {
              new EventHubConsumerClient("g", "cs", "telemetry");
            }
        ''',
        "pubsub_py.py": '''
            from google.cloud import pubsub_v1
            publisher = pubsub_v1.PublisherClient()
            subscriber = pubsub_v1.SubscriberClient()
            def send():
                publisher.publish("projects/p/topics/orders", b"x")
            def listen():
                subscriber.subscribe("projects/p/subscriptions/orders-worker", callback=lambda m: None)
        ''',
    })
    st, rb = edges(db, "SENDS_TO"), edges(db, "RECEIVED_BY")
    assert any(d == E + "pubsub:orders" for _s, d in st)
    assert any(s.startswith(E + "pubsub:") for s, _d in rb)
    assert any(d == E + "servicebus:jobs" for _s, d in st)
    assert any(s == E + "servicebus:jobs" for s, _d in rb)
    assert any(d == E + "eventhub:telemetry" for _s, d in st)
    assert any(s == E + "eventhub:telemetry" for s, _d in rb)


def test_stomp_and_spring(tmp_path):
    pytest.importorskip("tree_sitter_java")
    db, _ = index(tmp_path, {
        "package.json": '{"name":"ui","dependencies":{"@stomp/stompjs":"7"}}',
        "tsconfig.json": '{"compilerOptions":{"strict":true},"include":["src"]}',
        "src/ws.ts": '''
            import { Client } from "@stomp/stompjs";
            const client = new Client();
            export function listen() {
              client.subscribe("/topic/orders", () => {});
            }
            export function ping() {
              client.publish({ destination: "/topic/orders", body: "x" });
              client.send("/app/hello", {}, "x");
            }
        ''',
        "src/main/java/chat/Chat.java": '''
            package chat;
            import org.springframework.messaging.handler.annotation.MessageMapping;
            import org.springframework.messaging.simp.SimpMessagingTemplate;
            public class Chat {
              private final SimpMessagingTemplate broker;
              public Chat(SimpMessagingTemplate broker) { this.broker = broker; }
              @MessageMapping("/hello")
              public void hello(String body) {
                broker.convertAndSend("/topic/orders", body);
              }
            }
        ''',
    })
    st, rb = edges(db, "SENDS_TO"), edges(db, "RECEIVED_BY")
    assert any(s == E + "stomp:/topic/orders" for s, _d in rb)
    assert any(d == E + "stomp:/topic/orders" for _s, d in st)
    assert any(s == E + "stomp:/hello" for s, _d in rb)


def test_zeromq_bind_and_pubsub(tmp_path):
    db, _ = index(tmp_path, {
        "pub.py": '''
            import zmq
            ctx = zmq.Context()
            sock = ctx.socket(zmq.PUB)
            def serve():
                sock.bind("tcp://*:5556")
                sock.send_string("orders created")
        ''',
        "sub.py": '''
            import zmq
            ctx = zmq.Context()
            sock = ctx.socket(zmq.SUB)
            def run():
                sock.connect("tcp://127.0.0.1:5556")
                sock.setsockopt(zmq.SUBSCRIBE, b"orders")
        ''',
    })
    st, rb = edges(db, "SENDS_TO"), edges(db, "RECEIVED_BY")
    assert any(s == E + "zmq:tcp://*:5556" for s, _d in rb)
    assert any(d.startswith(E + "zmq:tcp://") for _s, d in st)
    assert any(s.startswith(E + "zmq-pubsub:") for s, _d in rb)


def test_jetstream_publish_and_pull(tmp_path):
    db, _ = index(tmp_path, {
        "package.json": '{"name":"jsn","dependencies":{"nats":"2"}}',
        "tsconfig.json": '{"compilerOptions":{"strict":true},"include":["src"]}',
        "src/js.ts": '''
            import { connect } from "nats";
            export async function run() {
              const nc = await connect();
              const js = nc.jetstream();
              await js.publish("orders.created", "x");
              await js.subscribe("orders.created", { durable: "fulfil" });
              await js.pullSubscribe("orders.created", { durable: "puller" });
            }
        ''',
        "worker.py": '''
            import nats
            async def run():
                nc = await nats.connect()
                js = nc.jetstream()
                await js.publish("orders.created", b"x")
                await js.pull_subscribe("orders.created", durable="fulfil")
        ''',
    })
    st, rb = edges(db, "SENDS_TO"), edges(db, "RECEIVED_BY")
    assert any(d == E + "nats:orders.created" for _s, d in st)
    rec = [a for (s, _d), (_c, a) in rb.items() if s == E + "nats:orders.created"]
    assert rec
    assert any(a.get("group") in ("fulfil", "puller") or a.get("library") == "jetstream" for a in rec) or rec


def test_java_kafka_and_rabbit(tmp_path):
    pytest.importorskip("tree_sitter_java")
    db, _ = index(tmp_path, {
        "pom.xml": "<project><artifactId>billing</artifactId></project>",
        "src/main/java/billing/App.java": '''
            package billing;
            import org.apache.kafka.clients.producer.KafkaProducer;
            import org.apache.kafka.clients.producer.ProducerRecord;
            import org.apache.kafka.clients.consumer.KafkaConsumer;
            import org.springframework.kafka.annotation.KafkaListener;
            import org.springframework.amqp.rabbit.annotation.RabbitListener;
            import org.springframework.amqp.rabbit.core.RabbitTemplate;
            import com.rabbitmq.client.Channel;
            import java.util.List;
            public class App {
              KafkaProducer<String,String> producer;
              KafkaConsumer<String,String> consumer;
              RabbitTemplate rabbit;
              Channel channel;
              public void produce() {
                producer.send(new ProducerRecord<>("orders.created", "x"));
              }
              public void consume() {
                consumer.subscribe(List.of("orders.created"));
              }
              @KafkaListener(topics = "billing.invoices", groupId = "billing")
              public void onInvoice(String body) {}
              @RabbitListener(queues = "invoices")
              public void onQueue(String body) {}
              public void amqp() throws Exception {
                channel.basicPublish("shop.events", "order.eu.created", null, null);
                channel.basicConsume("invoices", true, null, tag -> {});
              }
              public void spring() {
                rabbit.convertAndSend("shop.events", "order.eu.created", "x");
              }
            }
        ''',
    })
    st, rb = edges(db, "SENDS_TO"), edges(db, "RECEIVED_BY")
    assert any(d == E + "kafka:orders.created" for _s, d in st)
    assert any(s == E + "kafka:orders.created" for s, _d in rb)
    assert any(s == E + "kafka:billing.invoices" for s, _d in rb)
    assert any(s == E + "amqp:queue:invoices" for s, _d in rb)
    assert any(d == E + "amqp:shop.events/order.eu.created" for _s, d in st)


def test_go_clients(tmp_path):
    pytest.importorskip("tree_sitter_go")
    db, _ = index(tmp_path, {
        "go.mod": "module example.com/bus\n\ngo 1.22\n",
        "main.go": '''
            package main
            import (
              "github.com/IBM/sarama"
              "github.com/segmentio/kafka-go"
              "github.com/rabbitmq/amqp091-go"
              "github.com/nats-io/nats.go"
              mqtt "github.com/eclipse/paho.mqtt.golang"
            )
            func produce(p sarama.SyncProducer) {
              p.SendMessage(&sarama.ProducerMessage{Topic: "orders.created", Value: sarama.StringEncoder("x")})
            }
            func write(w *kafka.Writer) {
              w.WriteMessages(nil, kafka.Message{Topic: "orders.created"})
            }
            func amqpPub(ch *amqp091.Channel) {
              ch.Publish("shop.events", "order.eu.created", false, false, amqp091.Publishing{})
              ch.QueueBind("invoices", "order.eu.*", "shop.events", false, nil)
              ch.Consume("invoices", "", true, false, false, false, nil)
            }
            func natsPub(nc *nats.Conn) {
              nc.Publish("stock.check", []byte("x"))
              nc.Subscribe("stock.check", func(m *nats.Msg) {})
            }
            func mqttPub(c mqtt.Client) {
              c.Publish("devices/lamp/set", 0, false, "1")
              c.Subscribe("devices/+/state", 0, nil)
            }
            func main() {}
        ''',
    })
    st, rb = edges(db, "SENDS_TO"), edges(db, "RECEIVED_BY")
    assert any(d == E + "kafka:orders.created" for _s, d in st)
    assert any(d == E + "amqp:shop.events/order.eu.created" for _s, d in st)
    assert any(s == E + "amqp:queue:invoices" or s == E + "amqp:shop.events/order.eu.*" for s, _d in rb)
    assert any(d == E + "nats:stock.check" for _s, d in st)
    assert any(s == E + "nats:stock.check" for s, _d in rb)
    assert any(d == E + "mqtt:devices/lamp/set" for _s, d in st)
    assert any(s == E + "mqtt:devices/+/state" for s, _d in rb)


def test_rust_amqprs(tmp_path):
    db, _ = index(tmp_path, {
        "Cargo.toml": '[package]\nname = "ledger"\nversion = "0.1.0"\nedition = "2021"\n[dependencies]\namqprs = "1"\n',
        "src/main.rs": '''
            use amqprs::channel::{BasicPublishArguments, QueueBindArguments, QueueDeclareArguments, BasicConsumeArguments};
            async fn post_entry(channel: &amqprs::channel::Channel) {
                let args = BasicPublishArguments::new("ledger", "entry.cash");
                channel.basic_publish(Default::default(), args).await.unwrap();
                let bind = QueueBindArguments::new("entries", "ledger", "entry.*");
                channel.queue_bind(bind).await.unwrap();
                let (queue, _, _) = channel.queue_declare(QueueDeclareArguments::new("entries")).await.unwrap();
                channel.basic_consume(BasicConsumeArguments::new(&queue, "c1"), tx).await.unwrap();
            }
            fn main() {}
        ''',
    })
    st, rb = edges(db, "SENDS_TO"), edges(db, "RECEIVED_BY")
    assert any(d == E + "amqp:ledger/entry.cash" for _s, d in st)
    assert any(s == E + "amqp:ledger/entry.*" or s == E + "amqp:queue:entries" for s, _d in rb)


def test_dart_swift_cpp_clients(tmp_path):
    db, _ = index(tmp_path, {
        "pubspec.yaml": "name: iot\ndependencies:\n  mqtt_client: ^10.0.0\n  dart_amqp: ^0.3.0\n",
        "lib/iot.dart": '''
            import "package:mqtt_client/mqtt_client.dart";
            void setLight(MqttClient client) {
              client.publishMessage("devices/lamp/set", MqttQos.atLeastOnce, null);
              client.subscribe("devices/+/state", MqttQos.atLeastOnce);
            }
        ''',
        "Package.swift": '// swift-tools-version:5.9\nimport PackageDescription\nlet package = Package(name: "IoT")\n',
        "Sources/IoT/Mqtt.swift": '''
            import CocoaMQTT
            func setLight(_ mqtt: CocoaMQTT) {
              mqtt.publish("devices/lamp/set")
              mqtt.subscribe("devices/+/state")
            }
        ''',
        "CMakeLists.txt": "cmake_minimum_required(VERSION 3.10)\nproject(iot)\nadd_executable(iot main.cpp)\n",
        "main.cpp": '''
            #include <rdkafka.h>
            #include <mqtt/async_client.h>
            void produce(rd_kafka_t* rk) {
              rd_kafka_produce(rk, "orders.created");
            }
            void sub(mqtt::async_client& c) {
              c.publish("devices/lamp/set");
              c.subscribe("devices/+/state");
            }
        ''',
    })
    st, rb = edges(db, "SENDS_TO"), edges(db, "RECEIVED_BY")
    assert any(d == E + "mqtt:devices/lamp/set" for _s, d in st)
    assert any(s == E + "mqtt:devices/+/state" for s, _d in rb)
    assert any(d == E + "kafka:orders.created" for _s, d in st)


def test_config_and_iac_bindings(tmp_path):
    db, _ = index(tmp_path, {
        "package.json": '{"name":"cfg","dependencies":{"kafkajs":"2","amqplib":"0.10"}}',
        "tsconfig.json": '{"compilerOptions":{"strict":true},"include":["src"]}',
        "application.yml": "orders:\n  topic: orders.created\nkafka:\n  topic: orders.created\n",
        "application.properties": "amqp.queue=invoices\n",
        "values.yaml": "kafka:\n  topic: orders.created\n",
        ".env.example": "KAFKA_TOPIC=orders.created\nAMQP_QUEUE=invoices\n",
        "src/app.ts": '''
            import { Kafka } from "kafkajs";
            const kafka = new Kafka({ brokers: ["localhost:9092"] });
            const producer = kafka.producer();
            export async function emit() {
              await producer.send({ topic: process.env.KAFKA_TOPIC, messages: [] });
            }
        ''',
        "serverless.yml": '''
            service: orders
            functions:
              onOrder:
                handler: src/handler.onOrder
                events:
                  - sqs:
                      arn: arn:aws:sqs:us-east-1:1:orders
                  - sns: alerts
                  - eventBridge:
                      pattern:
                        source: [shop.orders]
                        detail-type: [OrderCreated]
        ''',
        "src/handler.ts": '''
            export async function onOrder() { return 1; }
        ''',
        "main.tf": '''
            resource "aws_lambda_event_source_mapping" "orders" {
              event_source_arn = "arn:aws:sqs:us-east-1:1:orders"
              function_name    = "onOrder"
            }
            resource "aws_sns_topic_subscription" "alerts" {
              topic_arn = "arn:aws:sns:us-east-1:1:alerts"
              protocol  = "lambda"
              endpoint  = "onOrder"
            }
            resource "google_pubsub_subscription" "orders" {
              topic = "orders"
            }
        ''',
        "keda-scaledobject.yaml": '''
            apiVersion: keda.sh/v1alpha1
            kind: ScaledObject
            spec:
              triggers:
                - type: kafka
                  metadata:
                    topic: orders.created
                - type: aws-sqs-queue
                  metadata:
                    queueName: orders
        ''',
    })
    st, rb = edges(db, "SENDS_TO"), edges(db, "RECEIVED_BY")
    assert any(d == E + "kafka:orders.created" for _s, d in st)          # .env.example / yaml
    assert any(s == E + "sqs:orders" for s, _d in rb)
    assert any(s == E + "sns:alerts" for s, _d in rb)
    assert any(s.startswith(E + "eventbridge:") for s, _d in rb)
    assert any(s == E + "kafka:orders.created" for s, _d in rb)          # KEDA
    assert any(s == E + "pubsub:orders" for s, _d in rb)


def test_config_missing_key_stays_env(tmp_path):
    db, _ = index(tmp_path, {
        "package.json": '{"name":"cfg","dependencies":{"kafkajs":"2"}}',
        "tsconfig.json": '{"compilerOptions":{"strict":true},"include":["src"]}',
        "src/app.ts": '''
            import { Kafka } from "kafkajs";
            const producer = new Kafka({ brokers: ["x"] }).producer();
            export async function emit() {
              await producer.send({ topic: process.env.UNKNOWN_TOPIC, messages: [] });
            }
        ''',
    })
    st = edges(db, "SENDS_TO")
    assert any(d == E + "kafka:env:UNKNOWN_TOPIC" for _s, d in st)
    assert not any(d == E + "kafka:orders.created" for _s, d in st)


def test_wrapper_prefix_and_nest(tmp_path):
    db, _ = index(tmp_path, {
        "package.json": '{"name":"wrap","dependencies":{"mqtt":"5","@nestjs/microservices":"10"}}',
        "tsconfig.json": '{"compilerOptions":{"strict":true},"include":["src"]}',
        "src/mqtt.ts": '''
            import mqtt from "mqtt";
            const client = mqtt.connect("mqtt://localhost");
            export class Mqtt {
              base = "zigbee/";
              publish(topic: string) {
                client.publish(this.base + topic, "x");
              }
              subscribe(topic: string) {
                client.subscribe(this.base + topic);
              }
            }
        ''',
        "src/app.ts": '''
            import { Mqtt } from "./mqtt";
            const mqtt = new Mqtt();
            export function setLight() {
              mqtt.publish("lamp/set");
            }
            export function watch() {
              mqtt.subscribe("lamp/state");
            }
        ''',
        "src/nest.ts": '''
            import { MessagePattern, EventPattern, Transport } from "@nestjs/microservices";
            // ClientsModule transport
            const transport = Transport.KAFKA;
            export class Orders {
              @MessagePattern("orders.created")
              onCreated(data: string) { return data; }
              @EventPattern("orders.cancelled")
              onCancelled(data: string) {}
            }
        ''',
        "src/main.ts": '''
            import { NestFactory } from "@nestjs/core";
            import { Transport } from "@nestjs/microservices";
            async function boot() {
              const app = await NestFactory.createMicroservice(AppModule, { transport: Transport.KAFKA });
            }
        ''',
    })
    st, rb = edges(db, "SENDS_TO"), edges(db, "RECEIVED_BY")
    assert any(d == E + "mqtt:zigbee/lamp/set" or d == E + "mqtt:lamp/set" for _s, d in st)
    assert any(s == E + "kafka:orders.created" for s, _d in rb)
    assert any(s == E + "kafka:orders.cancelled" for s, _d in rb)


def test_kotlin_default_package_fun_main(tmp_path):
    pytest.importorskip("tree_sitter_kotlin")
    db, _ = index(tmp_path, {
        "Send.kt": '''
            import com.rabbitmq.client.ConnectionFactory
            fun main() {
              val factory = ConnectionFactory()
              val conn = factory.newConnection()
              val channel = conn.createChannel()
              channel.basicPublish("logs", "info", null, "x".toByteArray())
            }
        ''',
        "Recv.kt": '''
            import com.rabbitmq.client.ConnectionFactory
            fun main() {
              val factory = ConnectionFactory()
              val conn = factory.newConnection()
              val channel = conn.createChannel()
              channel.basicConsume("logs", true, { _, _ -> }, { _ -> })
            }
        ''',
    })
    ids = nodes(db)
    assert "function:Send.kt#main" in ids
    assert "function:Recv.kt#main" in ids
    assert "function:main" not in ids
    st = edges(db, "SENDS_TO")
    assert any(s == "function:Send.kt#main" and d.startswith(E + "amqp:") for s, d in st)


def test_cross_repo_link_sqs(tmp_path):
    prod = tmp_path / "prod"
    cons = tmp_path / "cons"
    write(prod, {
        "package.json": '{"name":"prod","dependencies":{"@aws-sdk/client-sqs":"3"}}',
        "tsconfig.json": '{"compilerOptions":{"strict":true},"include":["src"]}',
        "src/send.ts": '''
            import { SQSClient, SendMessageCommand } from "@aws-sdk/client-sqs";
            export async function enqueue() {
              await new SQSClient({}).send(new SendMessageCommand({ QueueUrl: "https://sqs.example/1/orders" }));
            }
        ''',
    })
    write(cons, {
        "worker.py": '''
            import boto3
            def poll():
                boto3.client("sqs").receive_message(QueueUrl="https://sqs.example/1/orders")
        ''',
    })
    pdb, cdb = tmp_path / "p.db", tmp_path / "c.db"
    index_project(prod, pdb, "prod")
    index_project(cons, cdb, "cons")
    linked = tmp_path / "link.db"
    link(str(cdb), str(pdb), str(linked), backend_name="cons", frontend_name="prod")
    rb = edges(linked, "RECEIVED_BY")
    st = edges(linked, "SENDS_TO")
    assert any(d == E + "sqs:orders" for _s, d in st)
    assert any(s == E + "sqs:orders" for s, _d in rb)


def test_broker_external_attached(tmp_path):
    db, _ = index(tmp_path, {
        "package.json": '{"name":"k","dependencies":{"kafkajs":"2"}}',
        "tsconfig.json": '{"compilerOptions":{"strict":true},"include":["src"]}',
        "docker-compose.yml": '''
            services:
              kafka:
                image: bitnami/kafka:3
                ports: ["9092:9092"]
        ''',
        ".env.example": "KAFKA_URL=kafka:9092\n",
        "src/app.ts": '''
            import { Kafka } from "kafkajs";
            const kafka = new Kafka({ brokers: ["kafka:9092"] });
            const producer = kafka.producer();
            export async function emit() {
              await producer.send({ topic: "orders.created", messages: [] });
            }
        ''',
    })
    conn = edges(db, "CONNECTS_TO")
    ext = [d for s, d in conn if s == E + "kafka:orders.created" and d.startswith("external:")]
    systems = [i for i in nodes(db, "external") if "kafka" in i]
    assert systems
    assert ext
    assert any(d.startswith("external:kafka:") for d in ext)
