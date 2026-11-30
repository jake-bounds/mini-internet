import argparse
import asyncio
from dataclasses import dataclass
from itertools import count
import math
import os
from pathlib import Path
from random import Random
import secrets
import sys
import time

from mini_internet.config import NetworkConfig, load_config
from mini_internet.events import EventLogger
from mini_internet.packet import Packet
from mini_internet.transfer import (
    ACK_TIMEOUT,
    OBSERVATION_TIMEOUT,
    RETRY_LIMIT,
    TransferProtocol,
)

PROBE_TIMEOUT = 5
HOP_LIMIT = 5
TRANSFER_COMMAND = "/transfer "


@dataclass
class Args:
    addr: str
    topology: Path
    network_conditions: Path
    seed: int
    ack_timeout: float
    retry_limit: int
    best_effort: bool
    send_interval: float
    observation_timeout: float


@dataclass
class PendingProbe:
    packet: Packet
    timer: asyncio.TimerHandle
    send_time: float


class Host(asyncio.DatagramProtocol):
    addr: str
    loop: asyncio.AbstractEventLoop
    transport: asyncio.DatagramTransport
    pending_probes: dict[str, PendingProbe]

    def __init__(
        self,
        addr: str,
        loop: asyncio.AbstractEventLoop,
        network: NetworkConfig,
        rng: Random,
        logger: EventLogger | None = None,
        *,
        ack_timeout: float = ACK_TIMEOUT,
        retry_limit: int = RETRY_LIMIT,
        best_effort: bool = False,
        send_interval: float = 0.0,
        observation_timeout: float = OBSERVATION_TIMEOUT,
    ) -> None:
        super().__init__()
        self.addr = addr
        self.loop = loop
        self.network = network
        self.config = network.hosts[addr]
        self.rng = rng
        self.logger = logger if logger is not None else EventLogger(addr)
        self.pending_probes = {}
        self.probe_prefix = secrets.token_hex(8)
        self.probe_numbers = count(1)
        self.best_effort = best_effort
        self.transfer = TransferProtocol(
            addr,
            loop,
            self.send,
            self.logger,
            HOP_LIMIT,
            ack_timeout,
            retry_limit,
            send_interval,
            observation_timeout,
        )
        self.outgoing_transfers: set[asyncio.Task[None]] = set()

    def connection_made(self, transport):
        self.transport = transport
        self.logger.log("ready")

    def datagram_received(self, data, addr):
        """Called when some datagram is received."""
        try:
            packet = Packet.from_bytes(data)
        except (ValueError, KeyError, TypeError) as e:
            self.logger.log("drop", reason="malformed_packet", error=str(e))
            return

        self.logger.log("receive", packet)
        if packet.dest_addr != self.addr:
            self.logger.log("drop", packet, reason="wrong_destination")
            return

        if packet.msg_type == "echo":
            if packet.msg_id in self.pending_probes:
                self.recv_probe(packet)
            else:
                self.logger.log("unmatched_response", packet, reason="no_pending_probe")
            return

        if packet.msg_type == "probe":
            echo = Packet(
                self.addr,
                packet.source_addr,
                packet.msg_id,
                HOP_LIMIT,
                "echo",
                packet.payload,
            )
            self.send(echo)
            return

        if packet.msg_type in ("data", "ack", "once"):
            self.transfer.receive(packet)
            return

        self.logger.log(
            "deliver", packet, payload=packet.payload.decode(errors="replace")
        )

    def send(self, packet: Packet):
        router_port = self.network.routers[self.config.router_addr].host_port
        next_hop = ("127.0.0.1", router_port)

        payload = packet.to_bytes()

        # Link loss
        loss_prob = self.config.loss.get(self.config.router_addr, 0)
        if self.rng.random() < loss_prob:
            self.logger.log(
                "drop",
                packet,
                next_hop=self.config.router_addr,
                reason="random_link_drop" if loss_prob < 1 else "injected_loss",
            )
            return

        # Link delay
        delay = self.config.delays.get(self.config.router_addr, 0)

        def send():
            self.transport.sendto(payload, next_hop)
            self.logger.log("send", packet, next_hop=self.config.router_addr)

        if delay == 0:
            send()
        else:
            self.loop.call_later(delay / 1000, send)

    def send_probe(self, dest_addr: str, payload: bytes):
        msg_id = f"{self.probe_prefix}:{next(self.probe_numbers)}"
        packet = Packet(self.addr, dest_addr, msg_id, HOP_LIMIT, "probe", payload)
        start_time = time.monotonic()
        timer = self.loop.call_later(
            PROBE_TIMEOUT, self.norecv_probe, packet.msg_id, PROBE_TIMEOUT
        )
        self.pending_probes[packet.msg_id] = PendingProbe(packet, timer, start_time)
        self.logger.log("probe_start", packet, next_hop=self.config.router_addr)
        self.send(packet)

    def recv_probe(self, packet: Packet):
        time_recv = time.monotonic()
        pending = self.pending_probes.pop(packet.msg_id)
        pending.timer.cancel()
        self.logger.log(
            "response",
            packet,
            rtt_seconds=time_recv - pending.send_time,
            payload_matches=packet.payload == pending.packet.payload,
        )

    def norecv_probe(self, msg_id: str, timeout: int):
        pending = self.pending_probes.pop(msg_id)
        self.logger.log("timeout", pending.packet, timeout_seconds=timeout)

    def start_transfer(self, request: str):
        destination, _, count = request.partition(":")
        try:
            total = int(count)
            if not destination.strip() or total < 1:
                raise ValueError
        except ValueError:
            self.logger.log(
                "transfer_rejected",
                reason="Use /transfer <destination>:<count>",
            )
            return

        task = self.loop.create_task(
            self.transfer.send_sequence(destination.strip(), total, best_effort=self.best_effort)
        )
        self.outgoing_transfers.add(task)
        task.add_done_callback(self.outgoing_transfers.discard)


def parse_transfer_options(parser):
    parser.add_argument(
        "--ack-timeout",
        type=float,
        default=ACK_TIMEOUT,
        help="seconds to wait for a transfer acknowledgment",
    )
    parser.add_argument(
        "--retry-limit",
        type=int,
        default=RETRY_LIMIT,
        help="maximum retransmissions per transfer message",
    )
    parser.add_argument(
        "--best-effort", action="store_true",
        help="send each transfer message once without acknowledgments",
    )
    parser.add_argument(
        "--send-interval", type=float, default=0.0,
        help="minimum seconds between transfer data attempts",
    )
    parser.add_argument(
        "--observation-timeout", type=float, default=OBSERVATION_TIMEOUT,
        help="seconds to observe delivery after the last best-effort send",
    )
    args = parser.parse_args()
    if not math.isfinite(args.ack_timeout) or args.ack_timeout <= 0:
        parser.error("--ack-timeout must be finite and positive")
    if args.retry_limit < 0:
        parser.error("--retry-limit must be nonnegative")
    if not math.isfinite(args.send_interval) or args.send_interval < 0:
        parser.error("--send-interval must be finite and nonnegative")
    if not math.isfinite(args.observation_timeout) or args.observation_timeout <= 0:
        parser.error("--observation-timeout must be finite and positive")
    return args


def parse_args() -> Args:
    parser = argparse.ArgumentParser()
    parser.add_argument("--addr", required=True)
    parser.add_argument("--topology", type=Path, required=True)
    parser.add_argument("--network-conditions", type=Path, required=True)
    parser.add_argument(
        "--seed", type=int, default=int(os.environ.get("SEED", time.time()))
    )

    args = parse_transfer_options(parser)
    return Args(**args.__dict__)


async def start():
    args = parse_args()
    seed = f"{args.seed}:{args.addr}"
    logger = EventLogger(args.addr)
    logger.log(
        "start",
        seed=seed,
        topology=str(args.topology),
        network_conditions=str(args.network_conditions),
    )
    try:
        network = load_config(args.topology, args.network_conditions)
        if args.addr not in network.hosts:
            raise ValueError(f"Unknown host {args.addr}.")
    except (OSError, ValueError) as exc:
        logger.log("error", reason="invalid_configuration", error=str(exc))
        raise SystemExit(f"Cannot start host {args.addr}: {exc}") from exc

    cfg = network.hosts[args.addr]
    loop = asyncio.get_running_loop()
    host = Host(
        cfg.addr,
        loop,
        network,
        Random(seed),
        logger,
        ack_timeout=args.ack_timeout,
        retry_limit=args.retry_limit,
        best_effort=args.best_effort,
        send_interval=args.send_interval,
        observation_timeout=args.observation_timeout,
    )
    transport, protocol = await loop.create_datagram_endpoint(
        lambda: host, local_addr=("127.0.0.1", cfg.host_port)
    )

    print("To send a probe, type <dest_addr>:<msg> and press enter.", file=sys.stderr)

    try:

        while True:
            try:
                cin = await asyncio.to_thread(input)
            except EOFError:
                break

            if cin.startswith(TRANSFER_COMMAND):
                protocol.start_transfer(cin.removeprefix(TRANSFER_COMMAND))
                continue

            if cin.find(":") == -1:
                print(
                    "To send a probe, type <dest_addr>:<msg> separated by a colon and press enter.",
                    file=sys.stderr,
                )
                continue

            dest_addr, msg = cin.split(":", 1)
            protocol.send_probe(dest_addr, msg.encode())
        await asyncio.gather(*host.outgoing_transfers)
    finally:
        transport.close()


def main():
    asyncio.run(start())


if __name__ == "__main__":
    main()
