"""Measure the four core probe/echo conditions over three seeds each."""

import argparse
import asyncio
import csv
from pathlib import Path

from measurements.common import (
    DESTINATION, ROOT, SEEDS, SOURCE, launch_trial, local_topology, mean_spread, output_directory,
)
from measurements.probe_stats import probe_stats
from mini_internet.host import PROBE_TIMEOUT

CONDITIONS = ("delay0_loss0", "delay0_loss05", "delay100_loss0", "delay100_loss05")
PROBE_COUNT = 20
PROBE_INTERVAL = 0.2


async def run(output: Path) -> None:
    print(f"Core baseline | {PROBE_COUNT} probes per run | {PROBE_INTERVAL:g} s interval")
    print(f"Raw logs and results: {output}", flush=True)
    topology = local_topology(output)
    rows = []
    with (output / "results.csv").open("w", newline="") as results:
        writer = csv.DictWriter(results, fieldnames=(
            "condition", "seed", "probes", "responses", "timeouts", "mean_rtt_ms", "run_dir",
        ))
        writer.writeheader()
        for condition in CONDITIONS:
            for seed in SEEDS:
                label = f"{condition}-seed{seed}"
                print(f"Running {label}", flush=True)
                async with launch_trial(output, topology, label, condition, seed) as launcher:
                    for index in range(1, PROBE_COUNT + 1):
                        if index > 1:
                            await launcher.guard(asyncio.sleep(PROBE_INTERVAL))
                        await launcher.command(f"{SOURCE}:{DESTINATION}:baseline-{index}")
                    await launcher.guard(launcher.drained.wait(), timeout=PROBE_TIMEOUT + 1)
                responses, timeouts, mean_rtt = probe_stats(launcher.devices[SOURCE].log_path)
                row = dict(
                    condition=condition, seed=seed, probes=PROBE_COUNT, responses=responses,
                    timeouts=timeouts, mean_rtt_ms=mean_rtt,
                    run_dir=launcher.log_dir.relative_to(output),
                )
                writer.writerow(row)
                results.flush()
                rows.append(row)

    print(f"\n{'Condition':<20}{'Success %':>18}{'Mean RTT (ms)':>20}{'Timeouts':>16}")
    for condition in CONDITIONS:
        runs = [row for row in rows if row["condition"] == condition]
        success = mean_spread([100 * row["responses"] / row["probes"] for row in runs])
        rtt = mean_spread(
            [row["mean_rtt_ms"] for row in runs if row["mean_rtt_ms"] is not None], 2
        )
        timeouts = mean_spread([row["timeouts"] for row in runs])
        print(f"{condition:<20}{success:>18}{rtt:>20}{timeouts:>16}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "logs",
                        help="parent directory for the benchmark run")
    args = parser.parse_args()
    asyncio.run(run(output_directory(args.output_dir, "baseline")))


if __name__ == "__main__":
    main()
