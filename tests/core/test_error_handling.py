"""
Error handling: Demonstrate an unknown destination, an invalid packet, and a missing response.
Log the reason and keep the processes running; the waiting host must time out.
"""

import pytest

from mini_internet.packet import Packet


def test_unknown_destination_times_out(network_factory):
    network = network_factory()
    msg_id = network.probe(destination="Host 3")
    network.wait_event("Router A", "drop", reason="no_known_next_hop", msg_id=msg_id)
    network.wait_event("Host 1", "timeout", msg_id=msg_id)
    assert network.events("Router A", msg_id)[0]["destination"] == "Host 3"


@pytest.mark.parametrize("device", ["Router A", "Host 2"])
def test_malformed_packet_does_not_stop_communication(network_factory, device):
    network = network_factory()
    network.raw_send(device, b"\xff\xfe\x00garbage")
    network.wait_event(device, "drop", reason="malformed_packet")
    msg_id = network.probe(payload="still working")
    network.wait_event("Host 1", "response", msg_id=msg_id, payload_matches=True)


def test_oversized_packet_is_dropped_without_crashing(network_factory):
    network = network_factory()
    data = Packet("Host 1", "Host 2", "oversized", 5, "probe", b"x" * 2000).to_bytes()
    assert len(data) > 1200
    network.raw_send("Router A", data)
    network.wait_event("Router A", "drop", reason="oversized_packet")
    msg_id = network.probe(payload="normal size")
    network.wait_event("Host 1", "response", msg_id=msg_id, payload_matches=True)
