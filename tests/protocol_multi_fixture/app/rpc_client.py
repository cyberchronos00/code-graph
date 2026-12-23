import grpc

from protos import orders_pb2_grpc


def place(sku: str):
    channel = grpc.insecure_channel("orders:50051")
    stub = orders_pb2_grpc.OrdersStub(channel)
    return stub.Place(None)
