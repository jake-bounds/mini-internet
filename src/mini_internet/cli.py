"""Launch independent network processes and control hosts from one terminal."""

import argparse
import asyncio
from contextlib import nullcontext
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import secrets
import signal
import stat
import sys
import tempfile
from urllib.parse import quote

from mini_internet.config import NetworkConfig, load_config
from mini_internet.host import PROBE_TIMEOUT, TRANSFER_COMMAND, parse_transfer_options


@dataclass
class Device:
    process: asyncio.subprocess.Process
    log_path: Path
    error_path: Path
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    started: asyncio.Queue = field(default_factory=asyncio.Queue)


class Launcher:
    def __init__(self, config: NetworkConfig, args):
        self.config = config
        self.args = args
        self.devices: dict[str, Device] = {}
        self.readers: list[asyncio.Task] = []
        self.pending: set[tuple[str, str, str]] = set()
        self.drained = asyncio.Event()
        self.drained.set()
        self.failed = asyncio.get_running_loop().create_future()
        self.closing = False

    async def guard(self, operation, timeout=None):
        """Stop waiting for input/readiness if any device exits unexpectedly."""
        task = asyncio.create_task(operation)
        try:
            done, _ = await asyncio.wait(
                (task, self.failed),
                timeout=timeout,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if self.failed in done:
                raise RuntimeError(self.failed.result())
            if task not in done:
                raise TimeoutError("Timed out waiting for the network.")
            return task.result()
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def start(self):
        self.args.log_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir = Path(
            tempfile.mkdtemp(
                prefix=f"{quote(self.args.run_id, safe='')}-",
                dir=self.args.log_dir,
            )
        )
        print(f"Run: {self.args.run_id}  Seed: {self.args.seed}", file=sys.stderr)
        print(f"Logs: {self.log_dir}", file=sys.stderr)
        for module, configs in (
            ("router", self.config.routers),
            ("host", self.config.hosts),
        ):
            options = []
            if module == "host":
                options = [
                    "--ack-timeout",
                    str(self.args.ack_timeout),
                    "--retry-limit",
                    str(self.args.retry_limit),
                    "--send-interval",
                    str(self.args.send_interval),
                    "--observation-timeout",
                    str(self.args.observation_timeout),
                ]
                if self.args.best_effort:
                    options.append("--best-effort")
            for address in configs:
                filename = quote(address, safe=" ")
                error_path = self.log_dir / f"{filename}.stderr.log"
                with error_path.open("w") as errors:
                    process = await asyncio.create_subprocess_exec(
                        sys.executable,
                        "-u",
                        "-m",
                        f"mini_internet.{module}",
                        "--addr",
                        address,
                        "--topology",
                        str(self.args.topology),
                        "--network-conditions",
                        str(self.args.network_conditions),
                        "--seed",
                        str(self.args.seed),
                        *options,
                        env={**os.environ, "RUN_ID": self.args.run_id},
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=errors,
                    )
                device = Device(process, self.log_dir / f"{filename}.jsonl", error_path)
                self.devices[address] = device
                self.readers.append(
                    asyncio.create_task(self.read_events(address, device))
                )
                try:
                    await self.guard(device.ready.wait(), timeout=10)
                except TimeoutError as exc:
                    raise RuntimeError(
                        f"{address} did not become ready. See {error_path}"
                    ) from exc

    async def read_events(self, address, device):
        try:
            with device.log_path.open("w") as log:
                async for raw in device.process.stdout:
                    line = raw.decode()
                    log.write(line)
                    log.flush()
                    if self.args.verbose:
                        print(line, end="", flush=True)
                    event = json.loads(line)
                    kind = event["event"]
                    if kind == "ready":
                        device.ready.set()
                    elif kind in ("probe_start", "transfer_start"):
                        if kind == "probe_start":
                            key = (address, "probe", event["msg_id"])
                        else:
                            key = (address, "transfer", event["transfer_id"])
                        self.pending.add(key)
                        self.drained.clear()
                        device.started.put_nowait(event)
                    elif kind == "transfer_rejected":
                        print(event["reason"], file=sys.stderr)
                        device.started.put_nowait(event)
                    elif kind in (
                        "transfer_complete", "transfer_failed", "transfer_observation_end",
                    ):
                        self.pending.discard(
                            (address, "transfer", event["transfer_id"])
                        )
                        if not self.pending:
                            self.drained.set()
                        match kind:
                            case "transfer_complete":
                                result = "completed"
                            case "transfer_failed":
                                result = f"failed ({event['reason']})"
                            case "transfer_observation_end":
                                result = "finished observing best-effort delivery"
                        print(
                            f"{address}: transfer {event['transfer_id']} {result}",
                            file=sys.stderr,
                        )
                    elif kind in ("response", "timeout"):
                        self.pending.discard((address, "probe", event["msg_id"]))
                        if not self.pending:
                            self.drained.set()
                        if kind == "timeout":
                            result = "timed out"
                        elif not event["payload_matches"]:
                            result = "received a mismatched payload"
                        else:
                            result = f"response in {event['rtt_seconds'] * 1000:.2f} ms"
                        print(f"{address}: {event['msg_id']} {result}", file=sys.stderr)
            code = await device.process.wait()
            if not self.closing and not self.failed.done():
                detail = device.error_path.read_text().strip().splitlines()
                reason = f": {detail[-1]}" if detail else ""
                self.failed.set_result(
                    f"{address} exited with code {code}{reason}. See {device.error_path}"
                )
        except Exception as exc:
            if not self.closing and not self.failed.done():
                self.failed.set_result(f"Cannot read events from {address}: {exc}")

    async def command(self, line):
        line = line.strip()
        if line in ("quit", "exit"):
            return False
        if not line:
            return True
        if line in ("help", "hosts"):
            self.show_help()
            return True
        transfer = line.startswith(TRANSFER_COMMAND)
        fields = line.removeprefix(TRANSFER_COMMAND).split(":", 2)
        if len(fields) != 3 or not fields[1].strip():
            if transfer:
                print(
                    "Use /transfer <source>:<destination>:<positive count>.",
                    file=sys.stderr,
                )
            else:
                print(
                    "Use <source>:<destination>:<message>, or help/quit.",
                    file=sys.stderr,
                )
            return True
        source, destination, payload = fields
        source, destination = source.strip(), destination.strip()
        if source not in self.config.hosts:
            print(
                f"Unknown source host {source!r}. Type hosts to list hosts.",
                file=sys.stderr,
            )
            return True
        stream = self.devices[source].process.stdin
        prefix = TRANSFER_COMMAND if transfer else ""
        stream.write(f"{prefix}{destination}:{payload}\n".encode())
        await stream.drain()
        # Account for the operation before accepting EOF or another command.
        await self.guard(self.devices[source].started.get(), timeout=10)
        return True

    def show_help(self):
        print(f"Hosts: {', '.join(self.config.hosts)}", file=sys.stderr)
        print(
            "Send: <source>:<destination>:<message> (e.g. Host 1:Host 2:hello)",
            file=sys.stderr,
        )
        print("Transfer: /transfer <source>:<destination>:<count>", file=sys.stderr)
        print("Commands: hosts, help, quit. Ctrl-C stops immediately.", file=sys.stderr)

    async def console(self):
        print(
            f"Network ready: {len(self.config.routers)} routers, {len(self.config.hosts)} hosts.",
            file=sys.stderr,
        )
        self.show_help()
        stdin_fd = sys.stdin.fileno()
        mode = os.fstat(stdin_fd).st_mode
        is_terminal = sys.stdin.isatty()
        if stat.S_ISREG(mode) or (stat.S_ISCHR(mode) and not is_terminal):
            for line in sys.stdin:
                if not await self.command(line):
                    break
        else:
            # asyncio makes its input nonblocking. Stdin, stdout, and stderr
            # can share a terminal's open file description, so reopen it for input.
            input_stream = (
                open(os.ttyname(stdin_fd), "rb", buffering=0)
                if is_terminal
                else nullcontext(sys.stdin)
            )
            with input_stream as pipe:
                reader = asyncio.StreamReader()
                transport, _ = await asyncio.get_running_loop().connect_read_pipe(
                    lambda: asyncio.StreamReaderProtocol(reader),
                    pipe,
                )
                try:
                    while line := await reader.readline():
                        if not await self.command(line.decode()):
                            break
                finally:
                    transport.close()
        if self.pending:
            print("Waiting for pending network operations...", file=sys.stderr)
        has_transfer = any(kind == "transfer" for _, kind, _ in self.pending)
        await self.guard(
            self.drained.wait(), timeout=None if has_transfer else PROBE_TIMEOUT + 1
        )

    async def close(self):
        self.closing = True
        for device in self.devices.values():
            if device.process.returncode is None:
                try:
                    device.process.terminate()
                except ProcessLookupError:
                    pass
        try:
            await asyncio.wait_for(
                asyncio.gather(
                    *(device.process.wait() for device in self.devices.values())
                ),
                timeout=3,
            )
        except TimeoutError:
            for device in self.devices.values():
                if device.process.returncode is None:
                    try:
                        device.process.kill()
                    except ProcessLookupError:
                        pass
            await asyncio.gather(
                *(device.process.wait() for device in self.devices.values())
            )
        await asyncio.gather(*self.readers)
        for device in self.devices.values():
            device.process.stdin.close()


def parse_args():
    parser = argparse.ArgumentParser(
        description="Launch and control the mini-internet.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--topology",
        type=Path,
        default=Path("topology/upper.toml"),
        help="topology configuration",
    )
    parser.add_argument(
        "--network-conditions",
        type=Path,
        default=Path("conditions/none.toml"),
        help="link loss and delay configuration",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=os.environ.get("SEED", "1"),
        help="shared random seed (also reads SEED)",
    )
    parser.add_argument(
        "--run-id",
        default=os.environ.get("RUN_ID") or secrets.token_hex(4),
        help="shared run identifier (also reads RUN_ID)",
    )
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=Path("logs"),
        help="parent directory for run logs",
    )
    parser.add_argument(
        "--verbose", action="store_true", help="also stream JSON events to stdout"
    )
    return parse_transfer_options(parser)


async def run(args, config):
    launcher = Launcher(config, args)
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)
    try:
        await launcher.start()
        await launcher.guard(launcher.console())
    finally:
        await launcher.close()
        loop.remove_signal_handler(signal.SIGTERM)


def main():
    args = parse_args()
    try:
        config = load_config(args.topology, args.network_conditions)
        asyncio.run(run(args, config))
    except KeyboardInterrupt, asyncio.CancelledError:
        pass
    except (OSError, ValueError, RuntimeError, TimeoutError) as exc:
        raise SystemExit(f"Cannot run mini-internet: {exc}") from exc
