"""
Configurable paths: Demonstrate both the upper and lower paths by changing static tables between
runs. Show that sends go only to configured neighbors.
"""

import pytest


@pytest.mark.parametrize(
    "topology,middle,unused",
    [
        ("upper", "Router B", "Router C"),
        ("lower", "Router C", "Router B"),
    ],
)
def test_configurable_paths(network_factory, topology, middle, unused):
    network = network_factory(topology=topology)
    path = ["Host 1", "Router A", middle, "Router D", "Host 2"]
    for route in (path, path[::-1]):
        msg_id = network.probe(route[0], route[-1], f"path-{topology}-{route[0]}")
        network.wait_event(route[0], "response", msg_id=msg_id, payload_matches=True)
        for msg_type, packet_route in (("probe", route), ("echo", route[::-1])):
            for index in range(1, len(packet_route) - 1):
                device = packet_route[index]
                forwards = [
                    event
                    for event in network.events(device, msg_id)
                    if event["event"] == "forward" and event["msg_type"] == msg_type
                ]
                assert len(forwards) == 1
                assert forwards[0]["next_hop"] == packet_route[index + 1]
                assert forwards[0]["source"] == packet_route[0]
                assert forwards[0]["destination"] == packet_route[-1]

    for device, config in network.config["routers"].items():
        assert all(
            event["next_hop"] in config["neighbors"]
            for event in network.events(device)
            if event["event"] == "forward"
        )
    assert not network.events(unused, event="forward")
