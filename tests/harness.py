from contextlib import ExitStack
from dataclasses import dataclass
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
import tomllib

ROOT = Path(__file__).resolve().parents[1]
WAIT_TIMEOUT = 10


@dataclass
class Device:
    process: subprocess.Popen
    log_path: Path

    def log(self):
        return self.log_path.read_text()


@dataclass
class RouterEvent:
    run_id: str
    device: str
    timestamp: float
    msg_id: str
    msg_type: str
    source: str
    destination: str
    next_hop: str
    hop_limit: int
    action: str


class Network:
    def __init__(self, directory, topology="upper", conditions="none", seed=1):
        self.directory = directory
        self.directory.mkdir()
        self.topology_text = (ROOT / "topology" / f"{topology}.toml").read_text()
        self.config = tomllib.loads(self.topology_text)
        self.conditions_path = ROOT / "conditions" / f"{conditions}.toml"
        self.seed = seed
        self.devices = {}
        self.ports = {}
        self.run_id = directory.name

    def start(self):
        # Reserve a random port for each process and copy the topology file with those ports.
        with ExitStack() as reservations:
            sockets = {}
            replacements = {}
            for group in ("hosts", "routers"):
                for name, config in self.config[group].items():
                    sock = reservations.enter_context(
                        socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    )
                    sock.bind(("127.0.0.1", 0))
                    self.ports[name] = sock.getsockname()[1]
                    replacements[config["port"]] = self.ports[name]
                    sockets[name] = sock

            topology_path = self.directory / "topology.toml"
            topology_path.write_text(
                re.sub(
                    r"(?m)^port = (\d+)$",
                    lambda match: f"port = {replacements[int(match[1])]}",
                    self.topology_text,
                )
            )
            for group, module in (("routers", "router"), ("hosts", "host")):
                for name in self.config[group]:
                    sockets[name].close()
                    with (self.directory / f"{name}.log").open("w") as log:
                        process = subprocess.Popen(
                            [
                                sys.executable,
                                "-u",
                                "-m",
                                f"mini_internet.{module}",
                                "--addr",
                                name,
                                "--topology",
                                str(topology_path),
                                "--network-conditions",
                                str(self.conditions_path),
                                "--seed",
                                str(self.seed),
                            ],
                            cwd=ROOT,
                            env={**os.environ, "RUN_ID": self.run_id},
                            stdin=subprocess.PIPE,
                            stdout=log,
                            stderr=subprocess.STDOUT,
                            text=True,
                        )
                    self.devices[name] = Device(process, Path(log.name))
                    ready = (
                        f"Ready: {name}" if module == "router" else "To send a probe,"
                    )
                    self.wait_for(name, ready)

    def assert_alive(self):
        for name, device in self.devices.items():
            assert (
                device.process.poll() is None
            ), f"{name} exited with {device.process.returncode}\n{device.log()}"

    def wait_until(self, predicate, description, timeout=WAIT_TIMEOUT):
        deadline = time.monotonic() + timeout
        while True:
            self.assert_alive()
            result = predicate()
            if result:
                return result
            if time.monotonic() >= deadline:
                raise AssertionError(f"Timed out waiting for {description}")
            time.sleep(0.02)

    def wait_for(self, device, text, count=1, timeout=WAIT_TIMEOUT):
        return self.wait_until(
            lambda: self.log(device).count(text) >= count,
            f"{device}: {text!r} ({count} occurrences)",
            timeout,
        )

    def log(self, device):
        return self.devices[device].log()

    def probe(self, source="Host 1", destination="Host 2", payload="hello"):
        """Send through the host CLI and return its generated message ID."""
        before = len(re.findall(r"^Sending probe (\w+) to ", self.log(source), re.M))
        stream = self.devices[source].process.stdin
        stream.write(f"{destination}:{payload}\n")
        stream.flush()
        self.wait_for(source, "Sending probe ", count=before + 1)
        return re.findall(r"^Sending probe (\w+) to ", self.log(source), re.M)[before]

    def raw_send(self, device, data):
        """Inject malformed/oversized traffic without using a shell's /dev/udp."""
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.sendto(data, ("127.0.0.1", self.ports[device]))

    def events(self, device, msg_id=None):
        events = []
        for line in self.log(device).splitlines():
            fields = line.split(" | ")
            if len(fields) == 10:
                fields[2] = float(fields[2])
                fields[8] = int(fields[8])
                event = RouterEvent(*fields)
                if msg_id is None or event.msg_id == msg_id:
                    events.append(event)
        return events

    def diagnostics(self):
        return "\n".join(
            f"--- {name} (exit={device.process.poll()}) ---\n{device.log()}"
            for name, device in self.devices.items()
        )

    def close(self):
        for device in self.devices.values():
            if device.process.poll() is None:
                device.process.terminate()
        for device in self.devices.values():
            try:
                device.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                device.process.kill()
                device.process.wait(timeout=3)
            finally:
                device.process.stdin.close()
