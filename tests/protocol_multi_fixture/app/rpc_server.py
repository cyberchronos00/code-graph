import grpc

from protos import orders_pb2_grpc


class Orders(orders_pb2_grpc.OrdersServicer):
    def Place(self, request, context):
        return None


def serve():
    server = grpc.server(None)
    orders_pb2_grpc.add_OrdersServicer_to_server(Orders(), server)
