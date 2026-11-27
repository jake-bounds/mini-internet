"""Extract baseline probe metrics from a host's JSON Lines log."""

import json
from pathlib import Path
import statistics
import sys


def probe_stats(path: Path) -> tuple[int, int, float | None]:
    round_trips = []
    timeouts = 0
    for line in path.read_text().splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue  # Logs may include stderr's interactive instructions.
        if not isinstance(event, dict):
            continue
        if event.get("event") == "response" and event.get("payload_matches") is True:
            round_trips.append(event["rtt_seconds"] * 1000)
        elif event.get("event") == "timeout":
            timeouts += 1
    mean_rtt = statistics.mean(round_trips) if round_trips else None
    return len(round_trips), timeouts, mean_rtt


if __name__ == "__main__":
    responses, timeouts, mean_rtt = probe_stats(Path(sys.argv[1]))
    mean_rtt_text = f"{mean_rtt:.1f}" if mean_rtt is not None else ""
    print(f"{responses},{timeouts},{mean_rtt_text}")
