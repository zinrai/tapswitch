# tapswitch

A switch made of taps. It holds which bridge each of its ports is on, and
moves a port when asked to over HTTP, as a port's VLAN is changed on a real
switch. Use it in place of a switch in a lab whose machines are virtual: a
port is a guest's tap, a network is a host bridge.

It uses bridges, taps and `ip` only.

## Requirements

- Linux with `ip` (iproute2) and Python 3. No other package.
- Run as root: moving a tap between bridges needs it.
- The bridges exist already, for example created with
  [netshed](https://github.com/zinrai/netshed). tapswitch creates neither
  bridges nor taps.

## Usage

```bash
$ sudo ./tapswitch.py serve --config ports.json
```

The config file:

```json
{
  "listen": "10.0.10.1:8450",
  "state_path": "/run/tapswitch/ports.json",
  "ports": {
    "guest-0/0": { "tap": "tap-guest0-0", "network": "prov0" },
    "guest-0/1": { "tap": "tap-guest0-1", "network": "prov0" }
  }
}
```

- `listen` is the address and port it serves on.
- `state_path` is the file it keeps each port's network in. Its directory
  must exist.
- `ports` names each port, and gives the tap the port is and the bridge it
  starts on. A port's name is yours to choose, and may contain `/`.

Every key is required. tapswitch does not start when a bridge named in the
config does not exist.

Ask where a port is, and move it:

```bash
$ curl http://10.0.10.1:8450/ports
{"guest-0/0": "prov0", "guest-0/1": "prov0"}

$ curl http://10.0.10.1:8450/ports/guest-0/0
{"network": "prov0"}

$ curl -X PUT -d '{"network": "svc0"}' http://10.0.10.1:8450/ports/guest-0/0
{"network": "svc0"}
```

A port that is not in the config answers 404. A body without `network`, or a
network that is not a bridge on the host, answers 400 and moves nothing.

There is no authentication and no TLS: whoever reaches `listen` can move a
port. Listen on an address only the lab reaches.

## Behavior

Details the commands above do not convey:

**A port stays where it was put.** The config says where a port starts. Once
moved, it is on the network it was last put on, across a restart of
tapswitch, for as long as the state file exists. A port added to the config
later starts on the network the config gives it, and a port removed from the
config is forgotten.

**A tap that exists is moved at once.** The machine behind it keeps its link:
it sees the network around it change, not a cable pulled.

**A port whose tap does not exist is moved all the same.** Its machine is
off. Only the state changes.

**Whoever creates a tap plugs it in.** tapswitch does not watch for taps. The
program that starts a machine asks tapswitch which network each of its ports
is on, and attaches each tap to that bridge:

```bash
$ curl http://10.0.10.1:8450/ports/guest-0/0
{"network": "svc0"}
```

**At start, taps follow the state.** A tap that exists when tapswitch starts
is moved to the network its port is on, so what tapswitch answers and where
the taps are do not differ.

## What it does not do

- VLAN tags and trunks. A port is on one bridge.
- Taking a port's link down.
- Moving several ports in one request. Move them one by one.

## Tests

The tests move real taps between real bridges, in a network namespace of
their own, without root:

```bash
$ unshare -rnm sh -c 'mount -t sysfs sysfs /sys && python3 -m unittest'
```

They refuse to run anywhere else, and cannot run where an unprivileged user
may not create such a namespace.

## License

This project is licensed under the [MIT License](./LICENSE).
