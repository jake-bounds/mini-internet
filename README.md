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