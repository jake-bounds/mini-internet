"""
Multihop communication: With injected loss disabled, send at least 20 probes from each host and
verify matching responses and payloads. Trace one request and response through all routers on the
selected path.
"""


def test_multihop_communication(network_factory):
    network = network_factory(topology="upper", conditions="none")
    traced_id = None
    for source, destination in (("Host 1", "Host 2"), ("Host 2", "Host 1")):
        for number in range(20):
            msg_id = network.probe(source, destination, f"{source}-message-{number}")
            network.wait_for(source, f"Response received for probe {msg_id} in ")
            traced_id = msg_id

        assert network.log(source).count("Response received for probe ") == 20
        assert "bad payload" not in network.log(source)
        assert "No response" not in network.log(source)

    for device in ("Router A", "Router B", "Router D"):
        forwards = [
            event
            for event in network.events(device, traced_id)
            if event.action == "forward"
        ]
        assert len(forwards) == 2
        assert {event.msg_type for event in forwards} == {"probe", "echo"}
        assert all(event.run_id == network.run_id for event in forwards)
