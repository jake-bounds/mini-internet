"""Shared launcher setup for the core and Track B benchmarks."""

from contextlib import ExitStack, asynccontextmanager, redirect_stderr
from pathlib import Path
import re
import socket
import statistics
import tempfile
from types import SimpleNamespace

from mini_internet.cli import Launcher
from mini_internet.config import load_config
from mini_internet.transfer import ACK_TIMEOUT, OBSERVATION_TIMEOUT, RETRY_LIMIT

ROOT = Path(__file__).resolve().parents[1]
TOPOLOGY = ROOT / "topology" / "upper.toml"
SOURCE = "Host 1"
DESTINATION = "Host 2"
SEEDS = (1, 2, 3)


def output_directory(parent: Path, suite: str) -> Path:
    parent.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=f"{suite}-", dir=parent))


def local_topology(output: Path) -> Path:
    """Keep the upper routes and assign unused localhost ports for this suite."""
    path = output / TOPOLOGY.name
    with ExitStack() as sockets:
        def replace_port(match: re.Match) -> str:
            reservation = sockets.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
            reservation.bind(("127.0.0.1", 0))
            return f"{match[1]}{reservation.getsockname()[1]}"

        path.write_text(re.sub(r"(?m)^(port[ \t]*=[ \t]*)\d+", replace_port, TOPOLOGY.read_text()))
    return path


@asynccontextmanager
async def launch_trial(
    output: Path,
    topology: Path,
    label: str,
    condition: str,
    seed: int,
    *,
    best_effort: bool = False,
    ack_timeout: float = ACK_TIMEOUT,
    send_interval: float = 0.0,
):
    trial_dir = output / label
    trial_dir.mkdir()
    conditions = ROOT / "conditions" / "baseline" / f"{condition}.toml"
    args = SimpleNamespace(
        topology=topology,
        network_conditions=conditions,
        seed=seed,
        run_id=label,
        log_dir=trial_dir,
        verbose=False,
        best_effort=best_effort,
        ack_timeout=ack_timeout,
        retry_limit=RETRY_LIMIT,
        send_interval=send_interval,
        observation_timeout=OBSERVATION_TIMEOUT,
    )
    launcher = Launcher(load_config(topology, conditions), args)
    with (trial_dir / "launcher.stderr.log").open("w") as log, redirect_stderr(log):
        try:
            await launcher.start()
            yield launcher
        finally:
            await launcher.close()


def mean_spread(values, digits: int = 1) -> str:
    if not values:
        return "-"
    mean = statistics.mean(values)
    spread = statistics.stdev(values) if len(values) > 1 else 0
    return f"{mean:.{digits}f} ± {spread:.{digits}f}"
