"""
Hop-limit enforcement: Create an intentional forwarding loop using static tables and show that
the packet is discarded after a bounded number of hops.
"""


def test_hop_limit_bounds_forwarding_loop(network_factory):
    network = network_factory(topology="loop")
    msg_id = network.probe()
    network.wait_for("Router A", "drop (hop limit)")
    events = network.events("Router A", msg_id) + network.events("Router C", msg_id)
    forwards = [event for event in events if event.action == "forward"]
    drops = [event for event in events if event.action == "drop (hop limit)"]
    assert sorted(event.hop_limit for event in forwards) == [1, 2, 3, 4]
    assert len(drops) == 1
    assert drops[0].hop_limit == 0
    network.wait_for("Host 1", f"No response received for probe {msg_id} in ")
    assert "Response received" not in network.log("Host 1")
