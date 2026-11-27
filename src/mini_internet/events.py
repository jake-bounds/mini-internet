"""Shared JSON Lines event logging for network devices."""

import json
import os
import time

from mini_internet.packet import Packet


class EventLogger:
    def __init__(self, device: str, run_id: str | None = None):
        self.device = device
        self.run_id = (
            run_id if run_id is not None else os.environ.get("RUN_ID") or "norunid"
        )

    def log(
        self,
        event: str,
        packet: Packet | None = None,
        *,
        next_hop: str | None = None,
        reason: str | None = None,
        **details,
    ) -> None:
        record = {
            **details,
            "run_id": self.run_id,
            "device": self.device,
            "timestamp": time.time(),
            "event": event,
            "msg_id": packet.msg_id if packet else None,
            "msg_type": packet.msg_type if packet else None,
            "source": packet.source_addr if packet else None,
            "destination": packet.dest_addr if packet else None,
            "next_hop": next_hop,
            "hop_limit": packet.hop_limit if packet else None,
            "reason": reason,
        }
        print(json.dumps(record, ensure_ascii=True, allow_nan=False), flush=True)
