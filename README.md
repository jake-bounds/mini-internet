# Prereqs

You need `uv`

# Startup

Its best if you use vscode and use the run and debug. A launch task is already created which I have described how to use in the video.

If you want to start the programs manually, use uv:

First export the seed variable

```bash
export SEED=1
```

For a router

```bash
uv run router --addr "Router A" --topology topology/upper.toml --network-conditions conditions/none.toml
uv run router --addr "Router B" --topology topology/upper.toml --network-conditions conditions/none.toml
uv run router --addr "Router C" --topology topology/upper.toml --network-conditions conditions/none.toml
uv run router --addr "Router D" --topology topology/upper.toml --network-conditions conditions/none.toml
```

You will probably need to run each command in different terminals or termux.

For a host

```bash
uv run host --addr "Host 1" --topology topology/upper.toml --network-conditions conditions/none.toml
uv run host --addr "Host 2" --topology topology/upper.toml --network-conditions conditions/none.toml
```

You cannot send input to a router. You can send a message from a host by sending a line "<destination address>:<message>"

# Core tests

Run the acceptance scenarios with pytest:

```
uv run pytest
```

# Configuration

Configuration is in the topology and conditions directories.

# Event logs

Hosts and routers use the shared `EventLogger` in `src/mini_internet/events.py`.
Each event is one JSON object on stdout, flushed immediately. Interactive host
instructions go to stderr. Set the same `RUN_ID` for every process in a run;
without it the run identifier is `norunid`.

Every record includes `run_id`, `device`, `timestamp` (Unix seconds), `event`,
`msg_id`, `msg_type`, `source`, `destination`, `next_hop`, `hop_limit`, and `reason`.
Fields that are unavailable, such as packet identifiers for malformed traffic,
are `null`. The `start` event records the seed and topology/conditions paths.

Packet events include `send`, `receive`, `forward`, and `drop`. Drop reasons are
separate fields, such as `hop_limit`, `malformed_packet`, `injected_loss`, and
`random_link_drop`. Send/forward timestamps record the actual send, after any
configured link delay.

`probe_start` records a probe attempt before simulated loss or delay. A `response`
includes `payload_matches` and `rtt_seconds`, measured with a monotonic clock.
`timeout` includes `timeout_seconds`; a later echo produces `unmatched_response`.
The acceptance tests and `measurements/baseline.bash` read these fields rather
than matching human-readable sentences. Old pipe-delimited logs remain historical
evidence; the measurement helper expects the new JSON format.
