"""Baseline metrics count matching responses and retain failed-probe counts."""

import json

import pytest

from measurements.probe_stats import probe_stats


@pytest.mark.parametrize(
    "records,expected",
    [
        ([], (0, 0, None)),
        ([{"event": "timeout"}, {"event": "timeout"}], (0, 2, None)),
        (
            [
                {"event": "ready"},
                {"event": "response", "payload_matches": True, "rtt_seconds": 0.01},
                {"event": "response", "payload_matches": False, "rtt_seconds": 0.02},
                {"event": "timeout"},
                {"event": "unmatched_response"},
                {"event": "response", "payload_matches": True, "rtt_seconds": 0.03},
            ],
            (2, 1, 20.0),
        ),
    ],
)
def test_probe_metrics(tmp_path, records, expected):
    log = tmp_path / "host.log"
    log.write_text(
        "To send a probe, type <dest_addr>:<msg> and press enter.\n"
        + "\n".join(json.dumps(record) for record in records)
    )
    assert probe_stats(log) == expected
