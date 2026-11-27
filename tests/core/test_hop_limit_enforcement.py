"""
Hop-limit enforcement: Create an intentional forwarding loop using static tables and show that
the packet is discarded after a bounded number of hops.
"""


def test_hop_limit_bounds_forwarding_loop(network_factory):
    network = network_factory(topology="loop")
    msg_id = network.probe()
    network.wait_event("Router A", "drop", reason="hop_limit", msg_id=msg_id)
    events = network.events("Router A", msg_id) + network.events("Router C", msg_id)
    forwards = [event for event in events if event["event"] == "forward"]
    drops = [event for event in events if event["event"] == "drop" and event["reason"] == "hop_limit"]
    assert sorted(event["hop_limit"] for event in forwards) == [1, 2, 3, 4]
    assert len(drops) == 1
    assert drops[0]["hop_limit"] == 0
    network.wait_event("Host 1", "timeout", msg_id=msg_id)
    assert not network.events("Host 1", event="response")
