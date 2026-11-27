import argparse
import asyncio
from dataclasses import dataclass
import os
from pathlib import Path
from random import Random
import time

from mini_internet.config import NetworkConfig, load_config
from mini_internet.events import EventLogger
from mini_internet.packet import Packet


@dataclass
class Args:
    addr: str
    topology: Path
    network_conditions: Path
    seed: int


class Router(asyncio.DatagramProtocol):
    transport: asyncio.DatagramTransport

    def __init__(
        self,
        addr: str,
        loop: asyncio.AbstractEventLoop,
        network: NetworkConfig,
        rng: Random,
        logger: EventLogger | None = None,
    ) -> None:
        super().__init__()
        self.addr = addr
        self.loop = loop
        self.network = network
        self.config = network.routers[addr]
        self.rng = rng
        self.logger = logger if logger is not None else EventLogger(addr)
        self.pending_sends: set[asyncio.TimerHandle] = set()
        self.closed = loop.create_future()

    def connection_made(self, transport):
        self.transport = transport
        self.logger.log("ready")

    def connection_lost(self, exc):
        self._cancel_pending_sends()
        if not self.closed.done():
            self.closed.set_result(None)

    def _cancel_pending_sends(self):
        for timer in self.pending_sends:
            timer.cancel()
        self.pending_sends.clear()

    def close(self):
        self._cancel_pending_sends()
        self.transport.close()

    def datagram_received(self, data, addr):
        if len(data) > 1200:
            self.logger.log("drop", reason="oversized_packet")
            return

        try:
            packet = Packet.from_bytes(data)
        except (ValueError, KeyError, TypeError) as exc:
            self.logger.log("drop", reason="malformed_packet", error=str(exc))
            return

        if packet.dest_addr not in self.config.next_hop:
            self.logger.log("drop", packet, reason="no_known_next_hop")
            return
        next_hop_addr = self.config.next_hop[packet.dest_addr]
        self.logger.log("receive", packet, next_hop=next_hop_addr)

        if packet.dest_addr not in self.network.hosts:
            self.logger.log(
                "drop", packet, next_hop=next_hop_addr, reason="unknown_destination"
            )
            return

        packet.hop_limit -= 1
        if packet.hop_limit <= 0:
            self.logger.log("drop", packet, next_hop=next_hop_addr, reason="hop_limit")
            return

        # Link loss
        loss_prob = self.config.loss.get(next_hop_addr, 0)
        if self.rng.random() < loss_prob:
            self.logger.log(
                "drop",
                packet,
                next_hop=next_hop_addr,
                reason="random_link_drop" if loss_prob < 1 else "injected_loss",
            )
            return

        # Link delay
        dest_cfg = self.network.devices[next_hop_addr]
        delay = self.config.delays.get(next_hop_addr, 0)
        payload = packet.to_bytes()
        next_hop = ("127.0.0.1", dest_cfg.host_port)

        def send():
            self.transport.sendto(payload, next_hop)
            self.logger.log("forward", packet, next_hop=next_hop_addr)

        if delay == 0:
            send()
        else:

            def forward():
                self.pending_sends.remove(timer)
                send()

            timer = self.loop.call_later(delay / 1000, forward)
            self.pending_sends.add(timer)


def parse_args() -> Args:
    parser = argparse.ArgumentParser()
    parser.add_argument("--addr", required=True)
    parser.add_argument("--topology", type=Path, required=True)
    parser.add_argument("--network-conditions", type=Path, required=True)
    parser.add_argument(
        "--seed", type=int, default=int(os.environ.get("SEED", time.time()))
    )

    args = parser.parse_args()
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
        if args.addr not in network.routers:
            raise ValueError(f"Unknown router {args.addr}.")
    except (OSError, ValueError) as exc:
        logger.log("error", reason="invalid_configuration", error=str(exc))
        raise SystemExit(f"Cannot start router {args.addr}: {exc}") from exc

    loop = asyncio.get_running_loop()
    router = Router(args.addr, loop, network, Random(seed), logger)
    await loop.create_datagram_endpoint(
        lambda: router,
        local_addr=("127.0.0.1", router.config.host_port),
    )
    try:
        await router.closed
    finally:
        router.close()


def main():
    try:
        asyncio.run(start())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
