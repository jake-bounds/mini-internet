# Prereqs

You need `uv`

# Using the network

Sync dependencies:

```bash
uv sync --locked
```

Run the entire network:

```bash
uv run mini-internet
```

To view each devices logs in real time:

```bash
uv run mini-internet --verbose
```

Logs are printed as JSON lines. A helper script is included to map these JSON lines to human-readable messages:

```bash
./run.bash
```

You can also run routers and hosts individually:

```bash
uv run router --addr "Router A" --topology "topology/upper.toml" --network-conditions "conditions/none.toml"
```

```bash
uv run host --addr "Host 1" --topology "topology/upper.toml" --network-conditions "conditions/none.toml"
```

You can similarly supply those configuration flags to `mini-internet`.

## Configuration

View example topology files in [topology](./topology). View example network conditions files in [conditions](./conditions).

## Sending and transferring

From within mini-internet, send a probe from host to host:

```text
Host 1:Host 2:message
```

Or from a host process:

```text
Host 2:message
```

From within mini-internet, send a reliable transfer:

```text
/transfer Host 1:Host 2:sequence size
```

Or from a host process:

```
Host 2:sequence size
```

### Other commands

Within mini-internet:

* `hosts` lists the available hosts

* `help` shows the commands

* `quit` or EOF waits for pending probes and transfers, then stops all devices. Ctrl-C stops immediately.

For scripting, stdin may be piped or redirected from a command file:

# Core tests

Run the acceptance scenarios with pytest:

```
uv run pytest tests/core
```

# Measurements

```bash
uv run python -m measurements.baseline
uv run python -m measurements.compare_transfer
```

# Packet capture evidence

The [core capture](evidence/upper.pcap) shows a probe and echo. The
[Track B capture](evidence/track-b-retransmission.pcap) contains 46 UDP
packets captured on `lo0`. The [matching logs](evidence/track-b-retransmission.jsonl)
show Router B dropping the final ACK, Host 1 retrying DATA #5, and Host 2
recognizing the duplicate after delivering the message once.

On the upper path, the actual UDP endpoints are all at `127.0.0.1`. DATA
traverses Host 1 (31215), Router A (31217), Router B (31218), Router D (31220),
and Host 2 (31216). ACKs travel back on the same path. The JSON fields
`source_addr` and `dest_addr` identify the virtual end hosts, and `msg_id`
matches the DATA and ACK for a sequence number.

In Wireshark, the display filter `udp && frame contains "3a8845743ab9afd1:5"`
isolates the final message in this capture.

| Frames | Event |
| --- | --- |
| 33–36 | DATA #5 travels from Host 1 to Host 2. |
| 37–38 | ACK #5 reaches Router B. The drop appears in the router log. |
| 39–42 | About 250 ms after the first send, Host 1 retransmits DATA #5. |
| 43–46 | Host 2 ACKs the duplicate and the ACK reaches Host 1. |

To reproduce the exchange, capture on `lo0` with the capture filter
`udp and src portrange 31215-31220 and dst portrange 31215-31220` and run:

```bash
printf '/transfer Host 1:Host 2:5\nquit\n' |
  uv run mini-internet --topology topology/upper.toml \
    --network-conditions conditions/baseline/delay0_loss05.toml \
    --seed 3 --ack-timeout 0.25 --send-interval 0.02
```