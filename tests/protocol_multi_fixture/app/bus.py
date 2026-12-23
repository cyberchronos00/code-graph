from confluent_kafka import Consumer, Producer

from app.models import OrderCreated, OrderShipped

producer = Producer({"bootstrap.servers": "kafka:9092"})


def publish_created(sku: str, qty: int):
    payload: OrderCreated = OrderCreated(sku=sku, qty=qty)
    producer.produce("orders.created", payload)


def handle_created(msg: OrderCreated):
    consumer = Consumer({"bootstrap.servers": "kafka:9092", "group.id": "shop"})
    consumer.subscribe(["orders.created"])
    return msg.sku


def handle_shipped(msg: OrderShipped):
    consumer = Consumer({"bootstrap.servers": "kafka:9092", "group.id": "ship"})
    consumer.subscribe(["orders.shipped"])
    return msg.sku
