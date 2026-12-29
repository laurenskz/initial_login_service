import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, Iterable, List, TypeVar

import grpc

_channels: Dict[str, grpc.Channel] = {}
_lock = threading.Lock()


def make_channel(target: str) -> grpc.Channel:
    """The gRPC channel to ``host:port``, shared by every stub for that target.

    Port 443 means a TLS endpoint (Cloud Run); anything else is plaintext
    (local development, docker compose). One channel per target: each new one costs a TLS
    handshake, and a channel multiplexes concurrent calls over one HTTP/2 connection.
    """
    with _lock:
        channel = _channels.get(target)
        if channel is None:
            if target.endswith(":443"):
                channel = grpc.secure_channel(target, grpc.ssl_channel_credentials())
            else:
                channel = grpc.insecure_channel(target)
            _channels[target] = channel
        return channel


T = TypeVar("T")
R = TypeVar("R")

# For independent backend calls within one sign-up (fetching the admin's meals, adding the
# user's meals and goal groups): run them at once instead of one after another.
_pool = ThreadPoolExecutor(max_workers=16, thread_name_prefix="rpc")


def parallel_map(fn: Callable[[T], R], items: Iterable[T]) -> List[R]:
    """fn applied to every item at the same time; results in the items' order. The first
    exception is raised."""
    items = list(items)
    if len(items) <= 1:
        return [fn(x) for x in items]
    return [f.result() for f in [_pool.submit(fn, x) for x in items]]


def run_both(a: Callable[[], T], b: Callable[[], R]) -> "tuple[T, R]":
    """a() and b() at the same time."""
    fb = _pool.submit(b)
    return a(), fb.result()
