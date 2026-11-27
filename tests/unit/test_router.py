"""Async forwarding and cancellation of delayed packets during shutdown."""

import asyncio
from pathlib import Path
from random import Random
from unittest.mock import Mock

import pytest

from mini_internet.config import load_config
from mini_internet.packet import Packet
from mini_internet.router import Router

ROOT = Path(__file__).resolve().parents[2]


def make_router(loop):
    network = load_config(ROOT / "topology/upper.toml", ROOT / "conditions/none.toml")
    network.routers["Router A"].delays["Router B"] = 50
    router = Router("Router A", loop, network, Random(1))
    transport = Mock(spec=asyncio.DatagramTransport)
    router.connection_made(transport)
    return router, transport


def test_delayed_forward_does_not_block_another_link():
    async def scenario():
        router, transport = make_router(asyncio.get_running_loop())
        sent = asyncio.Queue()
        transport.sendto.side_effect = lambda data, addr: sent.put_nowait((data, addr))
        slow = Packet("Host 1", "Host 2", "slow", 5, "probe", b"delayed")
        fast = Packet("Host 2", "Host 1", "fast", 5, "echo", b"immediate")
        try:
            router.datagram_received(slow.to_bytes(), ("127.0.0.1", 12345))
            router.datagram_received(fast.to_bytes(), ("127.0.0.1", 12345))

            data, address = await asyncio.wait_for(sent.get(), timeout=1)
            assert Packet.from_bytes(data).msg_id == "fast"
            assert address == ("127.0.0.1", router.network.hosts["Host 1"].host_port)

            data, address = await asyncio.wait_for(sent.get(), timeout=1)
            forwarded = Packet.from_bytes(data)
            assert forwarded.msg_id == "slow"
            assert forwarded.payload == slow.payload
            assert forwarded.hop_limit == 4
            assert address == ("127.0.0.1", router.network.routers["Router B"].host_port)
        finally:
            router.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("shutdown", ["close", "connection_lost"])
def test_shutdown_cancels_delayed_forwards(shutdown):
    async def scenario():
        router, transport = make_router(asyncio.get_running_loop())
        packet = Packet("Host 1", "Host 2", "cancelled", 5, "probe", b"hello")
        try:
            router.datagram_received(packet.to_bytes(), ("127.0.0.1", 12345))
            if shutdown == "close":
                router.close()
            else:
                router.connection_lost(None)
                await asyncio.wait_for(router.closed, timeout=1)

            # Wait past the configured delay to catch sends after shutdown.
            await asyncio.sleep(0.1)
            transport.sendto.assert_not_called()
        finally:
            router.close()

    asyncio.run(scenario())
