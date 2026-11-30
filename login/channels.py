import grpc


def make_channel(target: str) -> grpc.Channel:
    """Open a gRPC channel to ``host:port``.

    Port 443 means a TLS endpoint (Cloud Run); anything else is plaintext
    (local development, docker compose).
    """
    if target.endswith(":443"):
        return grpc.secure_channel(target, grpc.ssl_channel_credentials())
    return grpc.insecure_channel(target)
