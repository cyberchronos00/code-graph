"""Inbound StatsD listener: not an outbound client."""


def serve():
    StatsDServer(("0.0.0.0", 8125)).serve()
