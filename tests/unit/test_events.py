"""Stable log fields, safe JSON encoding, and per-instance run context."""

import json

from mini_internet.events import EventLogger
from mini_internet.packet import Packet


def test_packet_events_capture_context_and_hop_limit(capsys):
    logger = EventLogger("Router A", run_id="run-1")
    packet = Packet("Host 1", "Host 2", "message-1", 2, "probe", b"hello")
    logger.log("receive", packet, next_hop="Router B")
    packet.hop_limit -= 1
    logger.log("forward", packet, next_hop="Router B")
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]

    assert [record["hop_limit"] for record in records] == [2, 1]
    assert [record["event"] for record in records] == ["receive", "forward"]
    for record in records:
        assert record["run_id"] == "run-1"
        assert record["device"] == "Router A"
        assert isinstance(record["timestamp"], float)
        assert record["msg_id"] == "message-1"
        assert record["msg_type"] == "probe"
        assert record["source"] == "Host 1"
        assert record["destination"] == "Host 2"
        assert record["next_hop"] == "Router B"
        assert record["reason"] is None


def test_unparseable_packet_has_explicit_null_fields(capsys):
    EventLogger("Router A", run_id="run-1").log(
        "drop", reason="malformed_packet", error="invalid JSON"
    )
    record = json.loads(capsys.readouterr().out)
    assert record["event"] == "drop"
    assert record["reason"] == "malformed_packet"
    assert record["error"] == "invalid JSON"
    for field in (
        "msg_id",
        "msg_type",
        "source",
        "destination",
        "hop_limit",
        "next_hop",
    ):
        assert record[field] is None


def test_payload_newlines_and_unicode_do_not_split_records(capsys):
    payload = 'hello\n"world" | café'
    logger = EventLogger("Host 2", run_id="run-1")
    packet = Packet("Host 1", "Host 2", "message-1", 2, "data", payload.encode())
    logger.log("deliver", packet, payload=payload)
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["payload"] == payload


def test_run_context_is_read_per_instance(monkeypatch, capsys):
    monkeypatch.setenv("RUN_ID", "first")
    first = EventLogger("Host 1")
    monkeypatch.setenv("RUN_ID", "second")
    second = EventLogger("Host 2")
    first.log("ready")
    second.log("ready")
    EventLogger("Router A", run_id="explicit").log("ready")
    monkeypatch.delenv("RUN_ID")
    EventLogger("Router B").log("ready")
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [record["run_id"] for record in records] == [
        "first",
        "second",
        "explicit",
        "norunid",
    ]
