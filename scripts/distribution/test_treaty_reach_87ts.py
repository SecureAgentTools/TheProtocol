"""87-TS: the reach table. /proc/net/tcp parsing, which sockets count as reachable, the table's rows against scripted connects. No docker."""
import pytest

import treaty_reach as tr
from treaty_walk import Refused

PROC = """  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode
   0: 00000000:1F40 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1000        0 1 1 ffff 100 0 0 10 0
   1: 0B00007F:8263 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 2 2 ffff 100 0 0 10 0
   2: 0A5E10AC:868C 0D5E10AC:20FB 06 00000000:00000000 03:00000F3E 00000000     0        0 0 3 ffff
   3: 0A5E10AC:20FB 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 3 3 ffff 100 0 0 10 0
"""


def test_only_listening_sockets_are_read_and_ports_are_hex():
    assert tr.parse_proc_net(PROC) == [("00000000", 8000), ("0B00007F", 0x8263), ("0A5E10AC", 8443)]


def test_a_socket_bound_to_loopback_is_not_reachable_and_one_bound_to_the_networks_address_is():
    assert tr.bound_widely("00000000", ["172.16.94.10"])
    assert not tr.bound_widely("0B00007F", ["172.16.94.10"])                    # 127.0.0.11, the docker resolver
    assert tr.bound_widely("0A5E10AC", ["172.16.94.10"])                        # 172.16.94.10 little-endian
    assert not tr.bound_widely("0A5E10AC", ["172.16.94.11"])


def test_sandbox_only():
    for ok in ("sbx-alpha-registry", "nt261219x91a-registry", "directory-sandbox-nginx", "cloud-op-sbxbetaop-teg", "sandbox-r-teg"):
        tr.sandbox(ok)
    for bad in ("eu-registry", "asia-teg", "amsterdam-registry", ""):
        with pytest.raises(Refused):
            tr.sandbox(bad)
    with pytest.raises(Refused):
        tr.connect_from("eu-registry", [("1.2.3.4", 8000)])


MEMBERS = {"nt261219x91a-registry": "172.16.94.46", "nt261219x91a-teg": "172.16.94.49", "sbx-alpha-registry": "172.16.94.10", "sbx-alpha-teg": "172.16.94.12",
           "sbx-beta-opa": "172.16.94.26", "sbx-alpha-spire-server": "172.16.94.9"}
LISTEN = {"sbx-alpha-registry": [(8000, True), (33379, False)], "sbx-alpha-teg": [(8080, True)], "sbx-beta-opa": [(8181, True)],
          "sbx-alpha-spire-server": [(8081, True), (8443, True)]}


def test_the_table_lists_the_other_networks_containers_only_and_marks_what_a_connect_reached():
    seen = {}

    def connect(caller, targets):
        seen["connect"] = (caller, list(targets))
        return ["open" if p in (8000, 8080, 8443) else "ConnectionRefusedError" for _ip, p in targets]

    def health(caller, targets):
        seen["health"] = list(targets)
        return ["200" for _ in targets]

    rows = tr.build("n", "nt261219x91a-registry", "sbx-alpha-", members=MEMBERS, listen=lambda name, ips: LISTEN.get(name, []), connect=connect, health=health)
    names = {r["container"] for r in rows}
    assert names == {"sbx-alpha-registry", "sbx-alpha-teg", "sbx-beta-opa", "sbx-alpha-spire-server"}                # the caller's own network is left out
    assert seen["connect"][0] == "nt261219x91a-registry"
    by = {(r["container"], r["port"]): r for r in rows}
    assert by[("sbx-alpha-registry", 8000)]["reachable"] and by[("sbx-alpha-registry", 8000)]["health"] == "200" and by[("sbx-alpha-registry", 8000)]["mine"]
    assert not by[("sbx-alpha-registry", 33379)]["reachable"]
    assert not by[("sbx-beta-opa", 8181)]["reachable"] and not by[("sbx-beta-opa", 8181)]["mine"]
    assert by[("sbx-alpha-spire-server", 8443)]["label"] == "spire-server bundle endpoint" and "health" not in by[("sbx-alpha-spire-server", 8443)]   # not a plain-HTTP port
    text = tr.render(rows, "nt261219x91a-registry", "n")
    assert text.startswith("WHICH PORTS A CONTAINER OF THE PARTNER NETWORK (nt261219x91a-registry)") and "8000* [registry app" in text and "GET /health 200" in text


def test_a_loopback_only_socket_is_never_connected_to():
    seen = {}
    rows = tr.build("n", "nt261219x91a-registry", "sbx-alpha-", members=MEMBERS,
                    listen=lambda name, ips: [(9999, False)] if name == "sbx-alpha-teg" else [], connect=lambda c, t: seen.setdefault("t", list(t)) and [],
                    health=lambda c, t: [])
    assert rows and rows[0]["result"] == "bound to loopback only" and not rows[0]["reachable"] and "t" not in seen


def test_a_caller_not_on_the_network_is_refused():
    with pytest.raises(Refused):
        tr.build("n", "nt261219x91a-registry", "sbx-alpha-", members={"sbx-alpha-registry": "1.1.1.1"})
