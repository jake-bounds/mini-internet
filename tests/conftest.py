import pytest

from tests.harness import Network

NETWORKS = pytest.StashKey[list[Network]]()


@pytest.fixture
def network_factory(tmp_path, request):
    """Create isolated networks and cleanup."""
    networks = request.node.stash[NETWORKS] = []

    def create(topology="upper", conditions="none", seed=1):
        network = Network(
            tmp_path / f"network-{len(networks)}", topology, conditions, seed
        )
        networks.append(network)
        network.start()
        return network

    try:
        yield create
    finally:
        for network in reversed(networks):
            network.close()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if report.failed:
        for network in item.stash.get(NETWORKS, []):
            report.sections.append(
                (f"Network logs: {network.directory}", network.diagnostics())
            )
