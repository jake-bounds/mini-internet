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
    ):
        self.address = address
        self.loop = loop
        self.send = send
        self.logger = logger
        self.hop_limit = hop_limit
        self.ack_timeout = ack_timeout
        self.retry_limit = retry_limit
        self.acknowledgments: dict[tuple[str, str], asyncio.Future[None]] = {}
        self.incoming: dict[tuple[str, str], IncomingTransfer] = {}

    async def send_sequence(self, destination: str, total: int) -> None:
        if total < 1:
            raise ValueError("Message count must be positive")
        transfer_id = secrets.token_hex(8)
        started_at = self.loop.time()
        retransmissions = 0
        for sequence in range(1, total + 1):
            packet = Packet(
                self.address,
                destination,
                f"{transfer_id}:{sequence}",
                self.hop_limit,
                "data",
                json.dumps({"total": total, "message": f"message-{sequence}"}).encode(),
            )
            if sequence == 1:
                self.logger.log(
                    "transfer_start",
                    packet,
                    transfer_id=transfer_id,
                    total=total,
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
            acknowledgment = self.loop.create_future()
            self.acknowledgments[key] = acknowledgment
            try:
                for attempt in range(self.retry_limit + 1):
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
                self.acknowledgments.pop(key)
                acknowledgment.cancel()

        self.logger.log(
            "transfer_complete",
            packet,
            transfer_id=transfer_id,
            total=total,
            retransmissions=retransmissions,
            elapsed_seconds=self.loop.time() - started_at,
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
            self.logger.log(
                "transfer_deliver",
                packet,
                transfer_id=transfer_id,
                sequence=sequence,
                total=total,
                payload=message,
            )
            if transfer.expiry is not None:
                transfer.expiry.cancel()

            # ACK can get lost until max retries, and so can next DATA, so wait both max retries.
            windows = 1 if sequence == total else 2
            linger = windows * (self.retry_limit + 1) * self.ack_timeout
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
