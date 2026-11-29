import asyncio
import json

import pytest

from mini_internet.events import EventLogger
from mini_internet.packet import Packet
from mini_internet.transfer import TransferProtocol


@pytest.mark.parametrize(
    ("drop_type", "drop_sequence"),
    [("data", 2), ("ack", 3)],
)
def test_transfer_recovers_from_a_one_time_drop(capsys, drop_type, drop_sequence):
    async def run():
        loop = asyncio.get_running_loop()
        hosts = {}
        dropped = False

        def send(packet: Packet):
            nonlocal dropped
            sequence = int(packet.msg_id.rsplit(":", 1)[1])
            if packet.msg_type == drop_type and sequence == drop_sequence and not dropped:
                dropped = True
                return
            received = Packet.from_bytes(packet.to_bytes())
            loop.call_soon(hosts[received.dest_addr].receive, received)

        for address in ("sender", "receiver"):
            hosts[address] = TransferProtocol(
                address, loop, send, EventLogger(address, "test"),
                hop_limit=5, ack_timeout=0.02, retry_limit=3,
            )
        await asyncio.wait_for(hosts["sender"].send_sequence("receiver", 3), timeout=2)
        assert dropped

    asyncio.run(run())
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [
        (event["sequence"], event["payload"])
        for event in events if event["event"] == "transfer_deliver"
    ] == [(1, "message-1"), (2, "message-2"), (3, "message-3")]
    retry, = [event for event in events if event["event"] == "transfer_retry"]
    assert retry["sequence"] == drop_sequence
    completion, = [event for event in events if event["event"] == "transfer_complete"]
    assert completion["retransmissions"] == 1
    duplicates = [event["sequence"] for event in events if event["event"] == "transfer_duplicate"]
    assert duplicates == ([3] if drop_type == "ack" else [])
