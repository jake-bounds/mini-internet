"""Configuration isolation, validation, and clear CLI startup failures."""

from pathlib import Path
import subprocess
import sys

import pytest

from mini_internet.config import load_config

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def config_files(tmp_path):
    topology = tmp_path / "topology.toml"
    conditions = tmp_path / "conditions.toml"
    topology.write_text((ROOT / "topology/upper.toml").read_text())
    conditions.write_text("")
    return topology, conditions


@pytest.mark.parametrize("topology", ["upper", "lower", "loop"])
def test_repository_topologies_are_valid(topology):
    config = load_config(ROOT / f"topology/{topology}.toml", ROOT / "conditions/none.toml")
    assert set(config.hosts) == {"Host 1", "Host 2"}
    assert set(config.routers) == {"Router A", "Router B", "Router C", "Router D"}
    assert config.devices["Host 1"] is config.hosts["Host 1"]
    assert config.devices["Router A"] is config.routers["Router A"]


@pytest.mark.parametrize(
    "conditions", sorted((ROOT / "conditions").rglob("*.toml")),
    ids=lambda path: str(path.relative_to(ROOT / "conditions")),
)
def test_repository_conditions_are_valid(conditions):
    load_config(ROOT / "topology/upper.toml", conditions)


def test_loads_are_independent():
    first = load_config(ROOT / "topology/upper.toml", ROOT / "conditions/loss.toml")
    second = load_config(ROOT / "topology/lower.toml", ROOT / "conditions/none.toml")
    assert first.routers["Router A"].next_hop["Host 2"] == "Router B"
    assert second.routers["Router A"].next_hop["Host 2"] == "Router C"
    assert first.routers["Router A"].loss["Router B"] == 0.3
    assert second.routers["Router A"].loss == {}

    second.routers["Router A"].loss["Router B"] = 1
    second.hosts["Host 1"].delays["Router A"] = 100
    assert first.routers["Router A"].loss["Router B"] == 0.3
    assert first.hosts["Host 1"].delays == {}


@pytest.mark.parametrize("port", ["0", "-1", "65536", "true", '"31215"'])
def test_invalid_ports_are_rejected(config_files, port):
    topology, conditions = config_files
    topology.write_text(topology.read_text().replace("port = 31215", f"port = {port}", 1))
    with pytest.raises(ValueError, match="Host 1 has invalid UDP port"):
        load_config(topology, conditions)


@pytest.mark.parametrize("old,new,error", [
    ("port = 31216", "port = 31215", "share UDP port"),
    ('[routers."Router A"]', '[routers."Host 1"]', "share an address"),
    ('router_addr = "Router A"', 'router_addr = "Missing"', "no such router"),
    ('neighbors = ["Router B", "Router C", "Host 1"]',
     'neighbors = ["Missing"]', "unknown neighbor"),
    ('neighbors = ["Router B", "Router C", "Host 1"]',
     'neighbors = "Router B"', "neighbors must be a list"),
    ('"Host 2" = "Router B"', '"Host 2" = "Router D"', "not in neighbors"),
    ('"Host 2" = "Router B"', '"Missing" = "Router B"', "route to unknown host"),
    ("port = 31215", "", "Invalid topology"),
])
def test_invalid_topology_is_rejected(config_files, old, new, error):
    topology, conditions = config_files
    assert old in topology.read_text()
    topology.write_text(topology.read_text().replace(old, new, 1))
    with pytest.raises(ValueError, match=error):
        load_config(topology, conditions)


@pytest.mark.parametrize("field,value,error", [
    ("loss", "-0.1", "loss must be"),
    ("loss", "1.1", "loss must be"),
    ("loss", "true", "loss must be"),
    ("loss", "nan", "loss must be"),
    ("loss", "inf", "loss must be"),
    ("loss", '"0.5"', "loss must be"),
    ("delay_ms", "-1", "delay_ms must be"),
    ("delay_ms", "true", "delay_ms must be"),
    ("delay_ms", "nan", "delay_ms must be"),
    ("delay_ms", "inf", "delay_ms must be"),
    ("delay_ms", '"100"', "delay_ms must be"),
])
def test_invalid_link_values_are_rejected(config_files, field, value, error):
    topology, conditions = config_files
    conditions.write_text(f'[links."Router A"."Router B"]\n{field} = {value}\n')
    with pytest.raises(ValueError, match=error):
        load_config(topology, conditions)


@pytest.mark.parametrize("source,destination", [
    ("Missing", "Router B"), ("Router A", "Missing"),
    ("Router A", "Router D"), ("Host 1", "Host 2"),
])
def test_conditions_require_a_configured_link(config_files, source, destination):
    topology, conditions = config_files
    conditions.write_text(f'[links."{source}"."{destination}"]\nloss = 0.5\n')
    with pytest.raises(ValueError, match="Conditions defined for"):
        load_config(topology, conditions)


@pytest.mark.parametrize("loss", [0, 1])
def test_link_value_boundaries_and_defaults(config_files, loss):
    topology, conditions = config_files
    conditions.write_text(f'[links."Host 1"."Router A"]\nloss = {loss}\n')
    config = load_config(topology, conditions)
    assert config.hosts["Host 1"].loss == {"Router A": loss}
    assert config.hosts["Host 1"].delays == {"Router A": 0}


def test_failed_load_does_not_change_existing_config(config_files):
    topology, conditions = config_files
    config = load_config(topology, conditions)
    conditions.write_text('[links."Router A"."Router B"]\nloss = 2\n')
    with pytest.raises(ValueError, match="loss must be"):
        load_config(topology, conditions)
    assert config.routers["Router A"].loss == {}
    assert config.routers["Router A"].next_hop["Host 2"] == "Router B"


@pytest.mark.parametrize("module,addr", [("host", "Host 1"), ("router", "Router A")])
@pytest.mark.parametrize("invalid", ["conditions", "address", "missing_file"])
def test_cli_reports_configuration_errors(config_files, module, addr, invalid):
    topology, conditions = config_files
    if invalid == "conditions":
        conditions.write_text('[links."Router A"."Router B"]\ndelay_ms = -1\n')
        error = "delay_ms must be"
    elif invalid == "address":
        addr = "Missing"
        error = f"Unknown {module} Missing"
    else:
        topology.unlink()
        error = "topology.toml"
    result = subprocess.run(
        [sys.executable, "-m", f"mini_internet.{module}", "--addr", addr,
         "--topology", str(topology), "--network-conditions", str(conditions)],
        cwd=ROOT, capture_output=True, text=True, timeout=10,
    )
    assert result.returncode != 0
    assert f"Cannot start {module} {addr}:" in result.stderr
    assert error in result.stderr
    assert "Traceback" not in result.stderr
