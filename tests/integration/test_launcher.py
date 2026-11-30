import asyncio
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import select
import signal
import socket
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from measurements.compare_transfer import transfer_stats
from mini_internet.cli import Launcher
from mini_internet.config import load_config

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def launcher_args(tmp_path):
    text = (ROOT / "topology/upper.toml").read_text()
    with ExitStack() as reservations:
        ports = {}
        for port in re.findall(r"(?m)^port = (\d+)$", text):
            sock = reservations.enter_context(
                socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            )
            sock.bind(("127.0.0.1", 0))
            ports[int(port)] = sock.getsockname()[1]
        text = re.sub(
            r"(?m)^port = (\d+)$", lambda match: f"port = {ports[int(match[1])]}", text
        )
    topology = tmp_path / "topology.toml"
    topology.write_text(text)
    return SimpleNamespace(
        topology=topology,
        network_conditions=ROOT / "conditions/none.toml",
        seed=7,
        run_id="launcher-test",
        log_dir=tmp_path / "logs",
        verbose=True,
        ack_timeout=0.1,
        retry_limit=2,
        best_effort=False,
        send_interval=0.0,
        observation_timeout=0.5,
    )


def command(args):
    return [
        sys.executable,
        "-u",
        "-m",
        "mini_internet",
        "--topology",
        str(args.topology),
        "--network-conditions",
        str(args.network_conditions),
        "--seed",
        str(args.seed),
        "--run-id",
        args.run_id,
        "--log-dir",
        str(args.log_dir),
        "--verbose",
        "--ack-timeout",
        str(args.ack_timeout),
        "--retry-limit",
        str(args.retry_limit),
    ]


def assert_ports_released(args, except_device=None):
    config = load_config(args.topology, args.network_conditions)
    for name, device in config.devices.items():
        if name != except_device:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.bind(("127.0.0.1", device.host_port))


@pytest.mark.parametrize("end", ["", "quit\n"])
def test_launcher_routes_both_hosts_and_drains_probes(launcher_args, end):
    result = subprocess.run(
        command(launcher_args),
        cwd=ROOT,
        input="help\ninvalid\nMissing:Host 2:no\nHost 1:Host 2:hello:there\nHost 2:Host 1:reply\n"
        + end,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    events = [json.loads(line) for line in result.stdout.splitlines()]
    assert len([event for event in events if event["event"] == "ready"]) == 6
    responses = [event for event in events if event["event"] == "response"]
    assert {event["device"] for event in responses} == {"Host 1", "Host 2"}
    assert len(responses) == 2
    assert all(event["payload_matches"] for event in responses)
    assert {event["run_id"] for event in events} == {"launcher-test"}
    assert all(
        event["seed"] == f"7:{event['device']}"
        for event in events
        if event["event"] == "start"
    )
    assert "Unknown source host" in result.stderr
    assert "Use <source>:<destination>:<message>" in result.stderr
    assert len(list(launcher_args.log_dir.glob("*/*.jsonl"))) == 6
    assert_ports_released(launcher_args)


def test_launcher_drains_transfer_and_reports_unreachable_destination(launcher_args):
    result = subprocess.run(
        command(launcher_args),
        cwd=ROOT,
        input="/transfer Host 1:Host 2:0\n"
        "/transfer Host 1:Host 2:3\n"
        "/transfer Host 2:Missing:3\nquit\n",
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    events = [json.loads(line) for line in result.stdout.splitlines()]
    deliveries = [event for event in events if event["event"] == "transfer_deliver"]
    assert [event["sequence"] for event in deliveries] == [1, 2, 3]
    assert {event["device"] for event in deliveries} == {"Host 2"}
    (complete,) = [event for event in events if event["event"] == "transfer_complete"]
    assert complete["device"] == "Host 1"
    (failed,) = [event for event in events if event["event"] == "transfer_failed"]
    assert (failed["device"], failed["reason"], failed["retransmissions"]) == (
        "Host 2",
        "retry_limit",
        launcher_args.retry_limit,
    )
    (rejected,) = [event for event in events if event["event"] == "transfer_rejected"]
    assert rejected["device"] == "Host 1"
    assert rejected["reason"] and rejected["reason"] in result.stderr
    assert_ports_released(launcher_args)


def test_best_effort_counts_deliveries_after_a_loss(launcher_args):
    launcher_args.network_conditions = ROOT / "conditions/baseline/delay0_loss05.toml"
    result = subprocess.run(
        command(launcher_args) + [
            "--best-effort", "--send-interval", "0.01", "--observation-timeout", "0.1",
        ],
        cwd=ROOT, input="/transfer Host 1:Host 2:20\nquit\n",
        capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 0, result.stderr
    events = [json.loads(line) for line in result.stdout.splitlines()]
    delivered = [event["sequence"] for event in events if event["event"] == "transfer_deliver"]
    assert delivered == [sequence for sequence in range(1, 21) if sequence != 14]
    assert not any(event["msg_type"] == "ack" for event in events)

    (sender,) = launcher_args.log_dir.glob("*/Host 1.jsonl")
    (receiver,) = launcher_args.log_dir.glob("*/Host 2.jsonl")
    stats = transfer_stats(sender, receiver)
    assert stats["unique_delivered"] == 19
    assert stats["delivery_fraction"] == 0.95
    assert stats["complete_sequence"] is False
    assert stats["retransmissions"] == 0
    assert stats["sender_outcome"] == "transfer_observation_end"
    assert_ports_released(launcher_args)


def test_verbose_transfer_with_shared_terminal(launcher_args):
    master, terminal = os.openpty()
    try:
        with subprocess.Popen(
            command(launcher_args),
            cwd=ROOT,
            stdin=terminal,
            stdout=terminal,
            stderr=terminal,
        ) as process:
            try:
                output = bytearray()
                deadline = time.monotonic() + 10
                while b"Commands: hosts, help, quit." not in output:
                    assert select.select(
                        [master], [], [], max(0, deadline - time.monotonic())
                    )[0], output
                    output.extend(os.read(master, 65536))

                os.write(master, b"/transfer Host 1:Host 2:100\nquit\n")
                # Leave the terminal unread while the transfer starts logging.
                time.sleep(0.2)
                assert os.get_blocking(
                    terminal
                ), "Reading commands made terminal output nonblocking"

                deadline = time.monotonic() + 10
                while process.poll() is None:
                    assert time.monotonic() < deadline, output[-1000:]
                    if select.select([master], [], [], 0.1)[0]:
                        output.extend(os.read(master, 65536))
                assert process.returncode == 0, output[-1000:]
            finally:
                if process.poll() is None:
                    process.kill()

        (host_log,) = launcher_args.log_dir.glob("*/Host 2.jsonl")
        events = [json.loads(line) for line in host_log.read_text().splitlines()]
        deliveries = [
            event["sequence"]
            for event in events
            if event["event"] == "transfer_deliver"
        ]
        assert deliveries == list(range(1, 101))
        (sender_log,) = launcher_args.log_dir.glob("*/Host 1.jsonl")
        sender_events = [
            json.loads(line) for line in sender_log.read_text().splitlines()
        ]
        assert any(event["event"] == "transfer_complete" for event in sender_events)
        assert_ports_released(launcher_args)
    finally:
        os.close(master)
        os.close(terminal)


def test_startup_failure_cleans_up_already_started_devices(launcher_args):
    config = load_config(launcher_args.topology, launcher_args.network_conditions)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as occupied:
        occupied.bind(("127.0.0.1", config.routers["Router B"].host_port))
        result = subprocess.run(
            command(launcher_args),
            cwd=ROOT,
            input="quit\n",
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert result.returncode != 0
        assert "Router B exited" in result.stderr
        assert "Address already in use" in result.stderr
        assert_ports_released(launcher_args, except_device="Router B")


@pytest.mark.parametrize("input_mode", ["file", "devnull"])
def test_redirected_input_exits_cleanly(launcher_args, tmp_path, input_mode):
    commands = tmp_path / "commands.txt"
    commands.write_text("Host 1:Host 2:from a file\n")
    with commands.open() as source:
        result = subprocess.run(
            command(launcher_args),
            cwd=ROOT,
            stdin=source if input_mode == "file" else subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
        )
    assert result.returncode == 0, result.stderr
    events = [json.loads(line) for line in result.stdout.splitlines()]
    responses = [event for event in events if event["event"] == "response"]
    assert len(responses) == (1 if input_mode == "file" else 0)
    assert_ports_released(launcher_args)


@pytest.mark.parametrize("stop_signal", [signal.SIGINT, signal.SIGTERM])
def test_interrupt_releases_all_device_ports(launcher_args, tmp_path, stop_signal):
    output = tmp_path / "launcher.stdout"
    errors = tmp_path / "launcher.stderr"
    with output.open("w") as stdout, errors.open("w") as stderr:
        process = subprocess.Popen(
            command(launcher_args),
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=stdout,
            stderr=stderr,
            text=True,
        )
    try:
        deadline = time.monotonic() + 10
        while True:
            assert process.poll() is None, errors.read_text()
            events = [
                json.loads(line)
                for line in output.read_text().splitlines(keepends=True)
                if line.endswith("\n")
            ]
            if sum(event["event"] == "ready" for event in events) == 6:
                break
            assert time.monotonic() < deadline, errors.read_text()
            time.sleep(0.02)
        process.send_signal(stop_signal)
        assert process.wait(timeout=10) == 0, errors.read_text()
        assert "Traceback" not in errors.read_text()
        assert_ports_released(launcher_args)
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=10)
        process.stdin.close()


def test_unexpected_device_exit_interrupts_an_idle_wait(launcher_args):
    async def scenario():
        config = load_config(launcher_args.topology, launcher_args.network_conditions)
        launcher = Launcher(config, launcher_args)
        try:
            await launcher.start()
            launcher.devices["Router A"].process.terminate()
            with pytest.raises(RuntimeError, match="Router A exited"):
                await asyncio.wait_for(
                    launcher.guard(asyncio.Event().wait()), timeout=3
                )
        finally:
            await launcher.close()

    asyncio.run(scenario())
    assert_ports_released(launcher_args)
