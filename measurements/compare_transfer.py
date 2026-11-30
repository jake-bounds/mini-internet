"""Compare best effort and stop-and-wait at 0% and 5% injected loss."""

import argparse
import asyncio
import csv
import json
from pathlib import Path

from measurements.common import (
    DESTINATION, ROOT, SEEDS, SOURCE, launch_trial, local_topology, mean_spread, output_directory,
)
from mini_internet.transfer import OBSERVATION_TIMEOUT, RETRY_LIMIT

CONDITIONS = {0: "delay0_loss0", 5: "delay0_loss05"}
MODES = ("best-effort", "stop-and-wait")
MESSAGE_COUNT = 100
SEND_INTERVAL = 0.02
ACK_TIMEOUT = 0.25


def read_events(path: Path):
    with path.open() as log:
        yield from (json.loads(line) for line in log)


def transfer_stats(sender_log: Path, receiver_log: Path) -> dict:
    sender_events = list(read_events(sender_log))
    start, = (event for event in sender_events if event["event"] == "transfer_start")
    transfer_id = start["transfer_id"]
    terminal, = (
        event for event in sender_events
        if event.get("transfer_id") == transfer_id and event["event"] in (
            "transfer_complete", "transfer_failed", "transfer_observation_end",
        )
    )
    deadline = terminal.get("observation_deadline")
    total = start["total"]
    unique_sequences = {
        event["sequence"] for event in read_events(receiver_log)
        if event["event"] == "transfer_deliver"
        and event["transfer_id"] == transfer_id
        and (deadline is None or event["delivered_at"] <= deadline)
    }
    return dict(
        messages=total,
        unique_delivered=len(unique_sequences),
        delivery_fraction=len(unique_sequences) / total,
        complete_sequence=len(unique_sequences) == total,
        retransmissions=terminal["retransmissions"],
        elapsed_seconds=terminal["elapsed_seconds"],
        sender_outcome=terminal["event"],
        failure_reason=terminal["reason"],
    )


async def run(output: Path) -> None:
    print(
        f"Track B | {MESSAGE_COUNT} messages per run | {1 / SEND_INTERVAL:g} data attempts/s max\n"
        f"Route: upper | Loss: Router A ↔ Router B | Added delay: 0 ms\n"
        f"ACK timeout: {ACK_TIMEOUT:g} s | Retries: {RETRY_LIMIT} | "
        f"Best-effort observation after final send: {OBSERVATION_TIMEOUT:g} s\n"
        f"Raw logs and results: {output}",
        flush=True,
    )
    topology = local_topology(output)
    rows = []
    with (output / "results.csv").open("w", newline="") as results:
        writer = csv.DictWriter(results, fieldnames=(
            "mode", "loss_percent", "seed", "messages", "unique_delivered",
            "delivery_fraction", "complete_sequence", "retransmissions", "elapsed_seconds",
            "sender_outcome", "failure_reason", "run_dir",
        ))
        writer.writeheader()
        for loss, condition in CONDITIONS.items():
            for mode in MODES:
                for seed in SEEDS:
                    label = f"{mode}-loss{loss}-seed{seed}"
                    print(f"Running {label}", flush=True)
                    async with launch_trial(
                        output, topology, label, condition, seed,
                        best_effort=mode == "best-effort", ack_timeout=ACK_TIMEOUT,
                        send_interval=SEND_INTERVAL,
                    ) as launcher:
                        await launcher.command(f"/transfer {SOURCE}:{DESTINATION}:{MESSAGE_COUNT}")
                        await launcher.guard(launcher.drained.wait())
                    row = dict(
                        mode=mode, loss_percent=loss, seed=seed,
                        run_dir=launcher.log_dir.relative_to(output),
                        **transfer_stats(
                            launcher.devices[SOURCE].log_path, launcher.devices[DESTINATION].log_path,
                        ),
                    )
                    writer.writerow(row)
                    results.flush()
                    rows.append(row)

    print(f"\n{'Mode':<17}{'Loss':>6}{'Delivery %':>18}{'Complete':>11}{'Retries':>15}{'Elapsed (s)':>17}")
    for loss in CONDITIONS:
        for mode in MODES:
            runs = [row for row in rows if row["loss_percent"] == loss and row["mode"] == mode]
            delivery = mean_spread([100 * row["delivery_fraction"] for row in runs])
            completed = f"{sum(row['complete_sequence'] for row in runs)}/{len(runs)}"
            retries = mean_spread([row["retransmissions"] for row in runs])
            elapsed = mean_spread([row["elapsed_seconds"] for row in runs], 2)
            print(f"{mode:<17}{loss:>5}%{delivery:>18}{completed:>11}{retries:>15}{elapsed:>17}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "logs",
                        help="parent directory for the benchmark run")
    args = parser.parse_args()
    asyncio.run(run(output_directory(args.output_dir, "transfer")))


if __name__ == "__main__":
    main()
