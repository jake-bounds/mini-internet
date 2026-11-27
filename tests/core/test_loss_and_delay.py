"""
Loss and delay: Force one drop, then exercise the random-loss and delay settings. Use logs to
distinguish an injected drop from a late response. The core need not recover a lost message.
"""

def test_forced_loss_is_logged_and_times_out(network_factory):
    network = network_factory(conditions="forced_loss")
    msg_id = network.probe()
    network.wait_event("Router A", "drop", reason="injected_loss", msg_id=msg_id)
    network.wait_event("Host 1", "timeout", msg_id=msg_id)
    assert not network.events("Host 2", msg_id, event="receive", msg_type="probe")


def test_seeded_random_loss_accounts_for_every_probe(network_factory):
    network = network_factory(conditions="loss", seed=1)
    ids = {network.probe(payload=f"loss-{number}") for number in range(20)}
    assert len(ids) == 20
    network.wait_until(
        lambda: len(network.events("Host 1", event="response"))
        + len(network.events("Host 1", event="timeout"))
        == 20,
        "all 20 probes to receive a response or time out",
    )
    dropped = {
        event["msg_id"] for event in network.events(
            "Router A", event="drop", reason="random_link_drop"
        )
    }
    replies = {
        event["msg_id"] for event in network.events("Host 1", event="response", payload_matches=True)
    }
    timeouts = {event["msg_id"] for event in network.events("Host 1", event="timeout")}
    assert dropped and replies
    assert replies.isdisjoint(timeouts)
    assert replies | timeouts == ids
    assert timeouts == dropped


def test_configured_delay_is_included_in_round_trip(network_factory):
    network = network_factory(conditions="delay")
    msg_id = network.probe()
    responses = network.wait_event(
        "Host 1", "response", msg_id=msg_id, payload_matches=True
    )
    assert responses[0]["rtt_seconds"] >= 0.5


def test_late_reply_is_distinguished_from_packet_loss(network_factory):
    network = network_factory(topology="lower", conditions="delay")
    msg_id = network.probe()
    network.wait_event("Host 1", "timeout", msg_id=msg_id)
    unmatched = network.wait_event(
        "Host 1", "unmatched_response", msg_id=msg_id, reason="no_pending_probe"
    )
    timeout = network.events("Host 1", msg_id, event="timeout")[0]
    assert timeout["timestamp"] <= unmatched[0]["timestamp"]
    assert not network.events("Host 1", event="response")
    assert any(
        event["msg_type"] == "echo" and event["event"] == "forward"
        for event in network.events("Router C", msg_id)
    )
    assert not any(
        event["event"] == "drop"
        for device in network.config["routers"]
        for event in network.events(device, msg_id)
    )
