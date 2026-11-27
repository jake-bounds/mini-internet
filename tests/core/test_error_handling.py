"""
Error handling: Demonstrate an unknown destination, an invalid packet, and a missing response.
Log the reason and keep the processes running; the waiting host must time out.
"""

import pytest

from mini_internet.packet import Packet


def test_unknown_destination_times_out(network_factory):
    network = network_factory()
    msg_id = network.probe(destination="Host 3")
    network.wait_for("Router A", "drop (no known next hop)")
    network.wait_for("Host 1", f"No response received for probe {msg_id} in ")
    assert network.events("Router A", msg_id)[0].destination == "Host 3"


@pytest.mark.parametrize(
    "device,error",
    [
        ("Router A", "drop (failed to decode)"),
        ("Host 2", "Malformed packet:"),
    ],
)
def test_malformed_packet_does_not_stop_communication(network_factory, device, error):
    network = network_factory()
    network.raw_send(device, b"\xff\xfe\x00garbage")
    network.wait_for(device, error)
    msg_id = network.probe(payload="still working")
    network.wait_for("Host 1", f"Response received for probe {msg_id} in ")


def test_oversized_packet_is_dropped_without_crashing(network_factory):
    network = network_factory()
    data = Packet("Host 1", "Host 2", "oversized", 5, "probe", b"x" * 2000).to_bytes()
    assert len(data) > 1200
    network.raw_send("Router A", data)
    network.wait_for("Router A", "drop (too large)")
    msg_id = network.probe(payload="normal size")
    network.wait_for("Host 1", f"Response received for probe {msg_id} in ")
