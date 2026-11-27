from dataclasses import dataclass, field
import math
from pathlib import Path
import tomllib


@dataclass
class HostConfig:
    addr: str
    router_addr: str
    host_port: int
    delays: dict[str, float]
    loss: dict[str, float]


@dataclass
class RouterConfig:
    addr: str
    neighbor_addrs: list[str]
    next_hop: dict[str, str]  # Destination host addr -> next router addr
    host_port: int
    delays: dict[str, float]
    loss: dict[str, float]


Addressable = HostConfig | RouterConfig


@dataclass
class NetworkConfig:
    hosts: dict[str, HostConfig]
    routers: dict[str, RouterConfig]
    devices: dict[str, Addressable] = field(init=False)

    def __post_init__(self):
        if not self.hosts.keys().isdisjoint(self.routers):
            raise ValueError("A host and router share an address.")
        self.devices = self.hosts | self.routers


def load_config(topology_path: Path, nc_path: Path) -> NetworkConfig:
    """Load an independent configuration; never mutate module-level state."""

    with open(topology_path, "rb") as f:
        top_cfg = tomllib.load(f)

    with open(nc_path, "rb") as f:
        nc_cfg = tomllib.load(f)

    try:
        config = NetworkConfig(
            hosts={
                addr: HostConfig(addr, v["router_addr"], v["port"], {}, {})
                for addr, v in top_cfg["hosts"].items()
            },
            routers={
                addr: RouterConfig(
                    addr, v["neighbors"], v["next_hop"], v["port"], {}, {}
                )
                for addr, v in top_cfg["routers"].items()
            },
        )
        _validate_topology(config)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"Invalid topology in {topology_path}: {exc}") from exc

    try:
        _load_conditions(config, nc_cfg.get("links", {}))
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"Invalid network conditions in {nc_path}: {exc}") from exc
    return config


def _validate_topology(config: NetworkConfig):
    ports: dict[int, str] = {}
    for device in config.devices.values():
        port = device.host_port
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError(
                f"{device.addr} has invalid UDP port {port!r}; expected 1..65535."
            )
        if port in ports:
            raise ValueError(f"{device.addr} and {ports[port]} share UDP port {port}.")
        ports[port] = device.addr

    for host in config.hosts.values():
        if host.router_addr not in config.routers:
            raise ValueError(
                f"{host.addr} has router {host.router_addr} but no such router is configured."
            )

    for router in config.routers.values():
        if not isinstance(router.neighbor_addrs, list) or not all(
            isinstance(addr, str) for addr in router.neighbor_addrs
        ):
            raise ValueError(f"{router.addr} neighbors must be a list of addresses.")
        for neighbor in router.neighbor_addrs:
            if neighbor not in config.devices:
                raise ValueError(f"{router.addr} has unknown neighbor {neighbor}.")
        for destination, next_hop in router.next_hop.items():
            if destination not in config.hosts:
                raise ValueError(
                    f"{router.addr} has route to unknown host {destination}."
                )
            if next_hop not in router.neighbor_addrs:
                raise ValueError(
                    f"{router.addr} has next hop {next_hop} not in neighbors."
                )


def _load_conditions(config: NetworkConfig, links: dict):
    for source, destinations in links.items():
        for destination, values in destinations.items():
            link = f"{source} -> {destination}"
            if source not in config.devices or destination not in config.devices:
                raise ValueError(
                    f"Conditions defined for non-existent link endpoints {link}."
                )
            device = config.devices[source]
            neighbors = (
                [device.router_addr]
                if isinstance(device, HostConfig)
                else device.neighbor_addrs
            )
            if destination not in neighbors:
                raise ValueError(
                    f"Conditions defined for {link} but no such link exists."
                )
            loss = values.get("loss", 0)
            delay = values.get("delay_ms", 0)
            if (
                type(loss) not in (int, float)
                or not math.isfinite(loss)
                or not 0 <= loss <= 1
            ):
                raise ValueError(
                    f"{link} loss must be a finite number between 0 and 1."
                )
            if type(delay) not in (int, float) or not math.isfinite(delay) or delay < 0:
                raise ValueError(
                    f"{link} delay_ms must be a finite non-negative number."
                )
            device.loss[destination] = loss
            device.delays[destination] = delay
