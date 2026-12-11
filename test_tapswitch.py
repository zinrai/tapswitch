import json
import os
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

import tapswitch

# These tests move real taps between real bridges, in a network namespace of
# their own:
#
#   unshare -rnm sh -c 'mount -t sysfs sysfs /sys && python3 -m unittest'

BRIDGES = ("red", "blue")
TAP = "tap0"


def ip(*args):
    subprocess.run(("ip",) + args, check=True)


def setUpModule():
    # Refuse anywhere else, not just fail: run as root on a host, the tests
    # would create and delete that host's links.
    if os.listdir("/sys/class/net") != ["lo"]:
        raise RuntimeError(
            "not in an empty network namespace; run: unshare -rnm sh -c "
            "'mount -t sysfs sysfs /sys && python3 -m unittest'"
        )
    ip("link", "set", "lo", "up")


def master_of(tap):
    return os.path.basename(os.readlink("/sys/class/net/%s/master" % tap))


class Switch:
    """A tapswitch on the namespace's loopback, started and stopped at will."""

    def __init__(self, directory, ports):
        self.config = {
            "listen": "127.0.0.1:0",
            "state_path": os.path.join(directory, "ports.json"),
            "ports": ports,
        }
        self.server = None

    def start(self):
        self.server = tapswitch.open_switch(self.config)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        if self.server is None:
            return
        self.server.shutdown()
        self.server.server_close()
        self.server = None

    def restart(self):
        self.stop()
        self.start()

    def request(self, method, path, body=None):
        url = "http://127.0.0.1:%d%s" % (self.server.server_address[1], path)
        req = urllib.request.Request(url, data=body, method=method)
        try:
            with urllib.request.urlopen(req) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            return error.code, json.load(error)

    def network_of(self, port):
        return self.request("GET", "/ports/" + port)[1]["network"]

    def put(self, port, network):
        body = json.dumps({"network": network}).encode("utf-8")
        return self.request("PUT", "/ports/" + port, body)[0]


class TapswitchTest(unittest.TestCase):
    def setUp(self):
        for bridge in BRIDGES:
            ip("link", "add", bridge, "type", "bridge")
            self.addCleanup(ip, "link", "del", bridge)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        # g/0 has a tap once a test plugs it in; g/1 never has one.
        self.switch = Switch(
            directory.name,
            {
                "g/0": {"tap": TAP, "network": "red"},
                "g/1": {"tap": "absent", "network": "red"},
            },
        )
        self.addCleanup(self.switch.stop)

    def plug_in(self, bridge):
        ip("tuntap", "add", "dev", TAP, "mode", "tap")
        self.addCleanup(ip, "link", "del", TAP)
        ip("link", "set", TAP, "master", bridge)

    def test_port_starts_on_the_network_of_the_config(self):
        self.switch.start()
        self.assertEqual(self.switch.network_of("g/0"), "red")

    def test_port_stays_where_it_was_put_across_a_restart(self):
        self.switch.start()
        self.switch.put("g/1", "blue")
        self.switch.restart()
        self.assertEqual(self.switch.network_of("g/1"), "blue")

    def test_port_added_to_the_config_starts_on_its_network(self):
        self.switch.start()
        self.switch.put("g/1", "blue")
        self.switch.config["ports"]["g/2"] = {"tap": "absent", "network": "blue"}
        self.switch.restart()
        self.assertEqual(self.switch.network_of("g/2"), "blue")
        self.assertEqual(self.switch.network_of("g/1"), "blue")

    def test_moving_a_port_moves_its_tap(self):
        self.plug_in("red")
        self.switch.start()
        self.assertEqual(self.switch.put("g/0", "blue"), 200)
        self.assertEqual(master_of(TAP), "blue")

    def test_port_without_a_tap_moves_all_the_same(self):
        self.switch.start()
        self.assertEqual(self.switch.put("g/1", "blue"), 200)
        self.assertEqual(self.switch.network_of("g/1"), "blue")

    def test_tap_is_moved_at_start_to_where_its_port_is(self):
        self.plug_in("blue")
        self.switch.start()
        self.assertEqual(master_of(TAP), "red")

    def test_unknown_port_is_refused(self):
        self.switch.start()
        self.assertEqual(self.switch.request("GET", "/ports/g/9")[0], 404)
        self.assertEqual(self.switch.put("g/9", "blue"), 404)

    def test_unknown_network_is_refused_and_moves_nothing(self):
        self.plug_in("red")
        self.switch.start()
        self.assertEqual(self.switch.put("g/0", "green"), 400)
        self.assertEqual(self.switch.network_of("g/0"), "red")
        self.assertEqual(master_of(TAP), "red")

    def test_body_without_a_network_is_refused(self):
        self.switch.start()
        status = self.switch.request("PUT", "/ports/g/0", b'{"vlan": 10}')[0]
        self.assertEqual(status, 400)
        self.assertEqual(self.switch.network_of("g/0"), "red")

    def test_switch_does_not_start_without_a_bridge_of_its_config(self):
        self.switch.config["ports"]["g/1"]["network"] = "green"
        with self.assertRaises(SystemExit):
            self.switch.start()


if __name__ == "__main__":
    unittest.main()
