"""End-to-end stop-and-wait transfer over the host's packet sender."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import json
import secrets

from mini_internet.events import EventLogger
from mini_internet.packet import Packet

ACK_TIMEOUT = 1.0
RETRY_LIMIT = 3
OBSERVATION_TIMEOUT = 0.5


@dataclass
class IncomingTransfer:
    total: int
    next_sequence: int = 1
    expiry: asyncio.TimerHandle | None = None


class TransferProtocol:
    def __init__(
        self,
        address: str,
        loop: asyncio.AbstractEventLoop,
        send: Callable[[Packet], None],
        logger: EventLogger,
        hop_limit: int,
        ack_timeout: float = ACK_TIMEOUT,
        retry_limit: int = RETRY_LIMIT,
        send_interval: float = 0.0,
        observation_timeout: float = OBSERVATION_TIMEOUT,
    ):
        self.address = address
        self.loop = loop
        self.send = send
        self.logger = logger
        self.hop_limit = hop_limit
        self.ack_timeout = ack_timeout
        self.retry_limit = retry_limit
        self.send_interval = send_interval
        self.observation_timeout = observation_timeout
        self.acknowledgments: dict[tuple[str, str], asyncio.Future[None]] = {}
        self.incoming: dict[tuple[str, str], IncomingTransfer] = {}

    async def send_sequence(
        self, destination: str, total: int, *, best_effort: bool = False
    ) -> None:
        if total < 1:
            raise ValueError("Message count must be positive")
        transfer_id = secrets.token_hex(8)
        started_at = self.loop.time()
        next_send_at = started_at
        retransmissions = 0
        mode = "best-effort" if best_effort else "stop-and-wait"
        attempts = 1 if best_effort else self.retry_limit + 1
        for sequence in range(1, total + 1):
            packet = Packet(
                self.address,
                destination,
                f"{transfer_id}:{sequence}",
                self.hop_limit,
                "once" if best_effort else "data",
                json.dumps({"total": total, "message": f"message-{sequence}"}).encode(),
            )
            if sequence == 1:
                self.logger.log(
                    "transfer_start",
                    packet,
                    transfer_id=transfer_id,
                    total=total,
                    mode=mode,
                    send_interval=self.send_interval,
                    observation_timeout=self.observation_timeout if best_effort else None,
                    ack_timeout=self.ack_timeout,
                    retry_limit=self.retry_limit,
                )
            if len(packet.to_bytes()) > 1200:
                self.logger.log(
                    "transfer_failed",
                    packet,
                    transfer_id=transfer_id,
                    sequence=sequence,
                    reason="oversized_packet",
                    retransmissions=retransmissions,
                    elapsed_seconds=self.loop.time() - started_at,
                )
                return

            key = (destination, packet.msg_id)
            acknowledgment = None
            if not best_effort:
                acknowledgment = self.loop.create_future()
                self.acknowledgments[key] = acknowledgment
            try:
                for attempt in range(attempts):
                    delay = next_send_at - self.loop.time()
                    if delay > 0:
                        await asyncio.sleep(delay)
                    if acknowledgment is not None and acknowledgment.done():
                        break
                    if attempt:
                        retransmissions += 1
                        self.logger.log(
                            "transfer_retry",
                            packet,
                            transfer_id=transfer_id,
                            sequence=sequence,
                            attempt=attempt + 1,
                        )
                    self.send(packet)
                    next_send_at = self.loop.time() + self.send_interval
                    if acknowledgment is None:
                        break
                    await asyncio.wait((acknowledgment,), timeout=self.ack_timeout)
                    if acknowledgment.done():
                        break
                else:
                    self.logger.log(
                        "transfer_failed",
                        packet,
                        transfer_id=transfer_id,
                        sequence=sequence,
                        reason="retry_limit",
                        retransmissions=retransmissions,
                        elapsed_seconds=self.loop.time() - started_at,
                    )
                    return
            finally:
                if acknowledgment is not None:
                    self.acknowledgments.pop(key)
                    acknowledgment.cancel()

        observation_deadline = None
        if best_effort:
            observation_deadline = self.loop.time() + self.observation_timeout
            await asyncio.sleep(self.observation_timeout)
        self.logger.log(
            "transfer_observation_end" if best_effort else "transfer_complete",
            packet,
            transfer_id=transfer_id,
            total=total,
            retransmissions=retransmissions,
            elapsed_seconds=self.loop.time() - started_at,
            observation_deadline=observation_deadline,
        )

    def deliver(self, packet: Packet, transfer_id: str, sequence: int, total: int, message: str):
        self.logger.log(
            "transfer_deliver", packet, transfer_id=transfer_id, sequence=sequence,
            total=total, payload=message, delivered_at=self.loop.time(),
        )

    def receive(self, packet: Packet) -> None:
        # Received ack of our sent packet
        if packet.msg_type == "ack":
            acknowledgment = self.acknowledgments.get(
                (packet.source_addr, packet.msg_id)
            )
            if (
                acknowledgment is not None
                and not acknowledgment.done()
                and not packet.payload
            ):
                acknowledgment.set_result(None)
            return

        try:
            transfer_id, sequence_text = packet.msg_id.rsplit(":", 1)
            sequence = int(sequence_text)
            data = json.loads(packet.payload)
            total, message = data["total"], data["message"]
            if not (
                transfer_id
                and sequence_text == str(sequence)
                and type(total) is int
                and 1 <= sequence <= total
                and isinstance(message, str)
            ):
                raise ValueError("Invalid transfer fields")
        except KeyError, ValueError, TypeError, RecursionError:
            self.logger.log("drop", packet, reason="malformed_transfer")
            return

        if packet.msg_type == "once":
            self.deliver(packet, transfer_id, sequence, total, message)
            return

        key = (packet.source_addr, transfer_id)
        transfer = self.incoming.get(key)

        # Incoming new transfer
        if transfer is None and sequence == 1:
            transfer = self.incoming[key] = IncomingTransfer(total)

        # Out of order packet or bad transfer
        if (
            transfer is None
            or transfer.total != total
            or sequence > transfer.next_sequence
        ):
            self.logger.log(
                "drop",
                packet,
                reason="unexpected_sequence",
                transfer_id=transfer_id,
                sequence=sequence,
            )
            return

        # Deliver packet
        if sequence == transfer.next_sequence:
            transfer.next_sequence += 1
            self.deliver(packet, transfer_id, sequence, total, message)
            if transfer.expiry is not None:
                transfer.expiry.cancel()

            # ACK can get lost until max retries, and so can next DATA, so wait both max retries.
            windows = 1 if sequence == total else 2
            linger = windows * (self.retry_limit + 1) * max(self.ack_timeout, self.send_interval)
            transfer.expiry = self.loop.call_later(linger, self.incoming.pop, key)

        # Duplicate packet
        else:
            self.logger.log(
                "transfer_duplicate",
                packet,
                transfer_id=transfer_id,
                sequence=sequence,
            )

        self.send(
            Packet(
                self.address,
                packet.source_addr,
                packet.msg_id,
                self.hop_limit,
                "ack",
                b"",
            )
        )
