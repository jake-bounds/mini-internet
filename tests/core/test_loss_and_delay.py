"""
Loss and delay: Force one drop, then exercise the random-loss and delay settings. Use logs to
distinguish an injected drop from a late response. The core need not recover a lost message.
"""

import re


def test_forced_loss_is_logged_and_times_out(network_factory):
    network = network_factory(conditions="forced_loss")
    msg_id = network.probe()
    network.wait_for("Router A", "drop (injected loss)")
    network.wait_for("Host 1", f"No response received for probe {msg_id} in ")
    assert "Received probe" not in network.log("Host 2")


def test_seeded_random_loss_accounts_for_every_probe(network_factory):
    network = network_factory(conditions="loss", seed=1)
    ids = {network.probe(payload=f"loss-{number}") for number in range(20)}
    assert len(ids) == 20
    network.wait_until(
        lambda: network.log("Host 1").count("Response received for probe ")
        + network.log("Host 1").count("No response received for probe ")
        == 20,
        "all 20 probes to receive a response or time out",
    )
    events = network.events("Router A")
    dropped = {
        event.msg_id for event in events if event.action == "drop (random link drop)"
    }
    replies = set(
        re.findall(
            r"^Response received for probe (\w+) in ", network.log("Host 1"), re.M
        )
    )
    timeouts = set(
        re.findall(
            r"^No response received for probe (\w+) in ", network.log("Host 1"), re.M
        )
    )
    assert dropped and replies
    assert replies.isdisjoint(timeouts)
    assert replies | timeouts == ids
    assert timeouts == dropped


def test_configured_delay_is_included_in_round_trip(network_factory):
    network = network_factory(conditions="delay")
    msg_id = network.probe()
    network.wait_for("Host 1", f"Response received for probe {msg_id} in ")
    elapsed = float(
        re.search(
            rf"Response received for probe {msg_id} in ([\d.]+) seconds\.",
            network.log("Host 1"),
        )[1]
    )
    assert elapsed >= 0.5  # Router A -> B has a configured 500 ms delay.


def test_late_reply_is_distinguished_from_packet_loss(network_factory):
    network = network_factory(topology="lower", conditions="delay")
    msg_id = network.probe()
    network.wait_for("Host 1", f"No response received for probe {msg_id} in ")
    network.wait_for(
        "Host 1", f"Received echo for a probe that wasn't sent by us ({msg_id})."
    )
    assert "Response received for probe" not in network.log("Host 1")
    assert any(
        event.msg_type == "echo" and event.action == "forward"
        for event in network.events("Router C", msg_id)
    )
    assert not any(
        event.action.startswith("drop")
        for device in network.config["routers"]
        for event in network.events(device, msg_id)
    )
