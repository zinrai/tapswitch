#!/usr/bin/env python3
import argparse
import http.server
import json
import os
import subprocess
import sys
import tempfile

# A switch made of taps: which network each of its ports is on, changed over
# HTTP as a port's VLAN is changed on a switch. A port is a tap, a network is
# a bridge.
#
#   GET /ports                 every port's network
#   GET /ports/<port>          one port's network
#   PUT /ports/<port>          {"network": "<bridge>"}: move the port


def fail(message):
    print("tapswitch: %s" % message, file=sys.stderr)
    sys.exit(1)


def load_config(path):
    with open(path) as handle:
        config = json.load(handle)
    # No default for any key: a switch that listens somewhere, or starts a
    # port on some network, that nobody wrote down is found out much later.
    for key in ("listen", "state_path", "ports"):
        if key not in config:
            fail("%s: no %s" % (path, key))
    for port in config["ports"]:
        for key in ("tap", "network"):
            if key not in config["ports"][port]:
                fail("%s: port %s has no %s" % (path, port, key))
    return config


def read_state(config):
    # The state file over the config, port by port: the config says where a
    # port starts, and a port stays where it was last put. Not the state file
    # as a whole: a port added to the config later is not in it.
    saved = {}
    if os.path.exists(config["state_path"]):
        with open(config["state_path"]) as handle:
            saved = json.load(handle)
    state = {}
    for port in config["ports"]:
        state[port] = saved.get(port, config["ports"][port]["network"])
    return state


def write_state(config, state):
    # Atomic: whoever starts a guest asks for a port's network at any time.
    directory = os.path.dirname(os.path.abspath(config["state_path"]))
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".ports-")
    with os.fdopen(fd, "w") as handle:
        json.dump(state, handle, indent=2, sort_keys=True)
        handle.write("\n")
    os.replace(tmp, config["state_path"])


def is_bridge(name):
    return "/" not in name and os.path.isdir("/sys/class/net/%s/bridge" % name)


def move_tap(tap, network):
    # No tap: whatever the port leads to is off. Whoever creates the tap asks
    # for the port's network and plugs it in there.
    if not os.path.exists("/sys/class/net/%s" % tap):
        return
    subprocess.run(["ip", "link", "set", tap, "master", network], check=True)


def check_networks(config, state):
    # At start, not at the first request: a port whose network is gone would
    # otherwise look fine until a guest is plugged into nothing.
    for port in sorted(config["ports"]):
        for network in (config["ports"][port]["network"], state[port]):
            if not is_bridge(network):
                fail("port %s: no such bridge: %s" % (port, network))


def move_taps(config, state):
    # The state decides, not where a tap happens to be: a tap plugged in by
    # hand while the switch was down would otherwise stay on a network the
    # switch does not report.
    for port in sorted(config["ports"]):
        move_tap(config["ports"][port]["tap"], state[port])


class Handler(http.server.BaseHTTPRequestHandler):
    def reply(self, status, doc):
        body = (json.dumps(doc, sort_keys=True) + "\n").encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def port_of_path(self):
        # Everything after /ports/, not one path segment: a port's name may
        # have a slash of its own.
        prefix = "/ports/"
        if not self.path.startswith(prefix):
            return None
        port = self.path[len(prefix) :]
        if port not in self.server.config["ports"]:
            return None
        return port

    def do_GET(self):
        state = read_state(self.server.config)
        if self.path == "/ports":
            self.reply(200, state)
            return
        port = self.port_of_path()
        if port is None:
            self.reply(404, {"error": "no such port"})
            return
        self.reply(200, {"network": state[port]})

    def do_PUT(self):
        config = self.server.config
        port = self.port_of_path()
        if port is None:
            self.reply(404, {"error": "no such port"})
            return
        length = int(self.headers.get("Content-Length", "0"))
        try:
            network = json.loads(self.rfile.read(length))["network"]
        except (ValueError, KeyError, TypeError):
            self.reply(400, {"error": 'body must be {"network": "<bridge>"}'})
            return
        if not isinstance(network, str) or not is_bridge(network):
            self.reply(400, {"error": "no such network: %s" % network})
            return
        # The state before the tap: a tap created between the two is plugged
        # in where the port is going, not where it was.
        state = read_state(config)
        state[port] = network
        write_state(config, state)
        move_tap(config["ports"][port]["tap"], network)
        self.reply(200, {"network": network})


def open_switch(config):
    state = read_state(config)
    check_networks(config, state)
    move_taps(config, state)
    host, port = config["listen"].rsplit(":", 1)
    # One request at a time, not a thread each: two moves of one port must
    # not interleave between the state and the tap.
    server = http.server.HTTPServer((host, int(port)), Handler)
    server.config = config
    return server


def cmd_serve(args):
    config = load_config(args.config)
    server = open_switch(config)
    print(
        "tapswitch: %d ports, listening on %s"
        % (len(config["ports"]), config["listen"])
    )
    sys.stdout.flush()
    server.serve_forever()
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="tapswitch",
        description="A switch made of taps: moves its ports between bridges.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="serve the ports of a config file")
    serve.add_argument("--config", required=True, metavar="PATH")
    return parser


def main():
    args = build_parser().parse_args()
    if args.command == "serve":
        return cmd_serve(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
