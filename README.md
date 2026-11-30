# Prereqs

You need `uv`

# Startup

From the repository root, install dependencies and start the entire network:

```bash
uv sync --locked
uv run mini-internet
```

or if you want to see logs for each process:

```bash
uv run mini-internet --verbose
./run.bash [--run-args]
```

The bash script adds the verbose flag and pipes the output to JQ for readability.

It generates a shared run ID and saves each device's JSON events and
stderr in a new run directory under `logs/`.

Send probes from either host in the same terminal:

```text
Host 1:Host 2:hello
Host 2:Host 1:hello back
quit
```

* `hosts` lists the available hosts

* `help` shows the commands

* `quit` or EOF waits for pending probes and transfers, then stops all devices. Ctrl-C stops immediately.

Device failures stop the launcher with an error and clean up the remaining processes.

Choose a different topology or conditions with the following flags:

```bash
uv run mini-internet --topology topology/lower.toml --network-conditions conditions/loss.toml --seed 2
```

`--run-id` and `--log-dir` customize the run identifier and parent log directory.

`SEED` and `RUN_ID` environment variables are also supported. 

`--verbose` to stream all device JSON events to stdout as well as saving them

`--help` to see the available options. 

For scripting, stdin may be piped or redirected from a command file:

# Core tests

Run the acceptance scenarios with pytest:

```
uv run pytest
```

# Measurements

```bash
uv run python -m measurements.baseline
uv run python -m measurements.compare_transfer
```

# Configuration

Configuration is in the topology and conditions directories.
