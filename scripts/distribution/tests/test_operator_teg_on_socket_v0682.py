"""V0682 82-S4: the operator bundle's TEG binds a unix socket shared with its two terminators, as a frame's TEG does.

A frame's TEG listens on a unix socket shared with its terminators alone since §MTLSHOPS T2 (2026-09-15); the operator
bundle's TEG kept a TCP listener on 0.0.0.0:8080 and a host port. From this release the bundle's TEG binds
/sock/teg/teg.sock (GUNICORN_BIND), publishes no port, and answers its healthcheck over the socket; nginx-teg (the
registry's calls, and /metrics for the host's Prometheus on its plain health listener) and nginx-federation (the
cross-TEG calls) are its only doors, and nothing in the bundle dials the TEG over TCP any more. The registry reaches the
TEG through https://nginx-teg:8443, the name the operator's certificate carries.
RED on stack d8852354 (the bundle before this change): the TEG binds 0.0.0.0:8080 with a host port, both proxies and
the registry's TEG_LAYER_URL dial it over TCP, and no socket volume exists. The controls show each check refusing the
shape it exists for.
"""
import re
from pathlib import Path

import pytest

TPL = Path(__file__).resolve().parents[1] / "nginx-templates"
COMPOSE = (TPL / "docker-compose.operator.yml").read_text(encoding="utf-8")
NGINX_TEG = (TPL / "nginx-teg.conf").read_text(encoding="utf-8")
NGINX_FED = (TPL / "nginx-federation.conf").read_text(encoding="utf-8")
SOCKET = "/sock/teg/teg.sock"
SOCKET_PASS = "proxy_pass http://unix:/sock/teg/teg.sock:;"


def _block(text, svc):
    m = re.search(rf"^  {re.escape(svc)}:\s*$", text, re.M)
    assert m, f"no {svc} block"
    nxt = re.compile(r"^  [A-Za-z0-9_.-]+:\s*$|^[A-Za-z]", re.M).search(text, m.end())
    return text[m.start():nxt.start() if nxt else len(text)]


def _uncommented(text):
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def _services(text):
    return re.findall(r"^  ([A-Za-z0-9_.-]+):\s*$", text.split("\nvolumes:", 1)[0], re.M)


def _teg_publishes_a_port(text):
    return bool(re.search(r"^    ports:\s*$", _block(text, "teg-layer"), re.M))


def _nginx_locations(conf):
    """{(listen, location): body} for each server block's locations."""
    out = {}
    for server in re.split(r"^server \{", conf, flags=re.M)[1:]:
        listen = re.search(r"^\s*listen\s+([^;]+);", server, re.M).group(1).strip()
        for m in re.finditer(r"^    location\s+([^{]+?)\s*\{(.*?)^    \}", server, re.M | re.S):
            out[(listen, m.group(1).strip())] = m.group(2)
    return out


def test_the_teg_binds_the_socket():
    assert re.search(rf"^      GUNICORN_BIND:\s*{re.escape('unix:' + SOCKET)}\s*$", _block(COMPOSE, "teg-layer"), re.M)


def test_the_teg_publishes_no_port():
    assert not _teg_publishes_a_port(COMPOSE)


def test_the_teg_healthcheck_asks_over_the_socket():
    hc = re.search(r"^    healthcheck:\n      (?:#.*\n      )*test:\s*(\[.*\])\s*$", _block(COMPOSE, "teg-layer"), re.M)
    assert hc and f'"--unix-socket", "{SOCKET}"' in hc.group(1) and "8080" not in hc.group(1), hc and hc.group(1)


def test_the_socket_volume_is_a_shared_tmpfs():
    vols = COMPOSE.split("\nvolumes:", 1)[1].split("\nnetworks:", 1)[0]
    m = re.search(r"^  sock-teg:\s*\n((?:    .*\n)+)", vols, re.M)
    assert m, "no sock-teg volume"
    assert "type: tmpfs" in m.group(1) and 'o: "mode=1777"' in m.group(1)


def test_only_the_teg_and_its_two_terminators_mount_the_socket():
    mounting = {svc for svc in _services(COMPOSE) if re.search(r"^      - sock-teg:/sock/teg\s*$", _block(COMPOSE, svc), re.M)}
    assert mounting == {"teg-layer", "nginx-teg", "nginx-federation"}, mounting


def test_nothing_in_the_bundle_dials_the_teg_over_tcp():
    for name, text in (("compose", COMPOSE), ("nginx-teg.conf", NGINX_TEG), ("nginx-federation.conf", NGINX_FED)):
        body = _uncommented(text)
        for shape in ("teg-layer:8080", "-teg:8080", "${TEG_UPSTREAM_HOST}", "$upstream_teg", "TEG_UPSTREAM_HOST:"):
            hits = [line.strip() for line in body.splitlines() if shape in line and "proxy_set_header Host" not in line]
            assert not hits, f"{name} still dials the TEG over TCP: {hits}"


def test_the_registry_reaches_the_teg_through_its_terminator():
    reg = _block(COMPOSE, "registry")
    assert re.search(r"^      TEG_LAYER_URL:\s*https://nginx-teg:8443\s*$", reg, re.M)
    assert re.search(r"^      TEG_API_BASE_URL:\s*https://nginx-teg:8443\s*$", reg, re.M)


def test_every_nginx_teg_location_that_reaches_the_teg_uses_the_socket():
    locs = _nginx_locations(NGINX_TEG)
    reaching = {k: v for k, v in locs.items() if "proxy_pass" in v}
    assert set(reaching) == {("8080", "= /metrics"), ("8443 ssl", "/api/v1/"), ("8443 ssl", "/health")}, sorted(reaching)
    for key, body in reaching.items():
        assert SOCKET_PASS in body, key


def test_the_mtls_locations_carry_the_marker_and_the_verdict():
    locs = _nginx_locations(NGINX_TEG)
    for key in (("8443 ssl", "/api/v1/"), ("8443 ssl", "/health")):
        assert "#OPDIST-MARKER# proxy_set_header X-TEG-Proxy-Auth" in locs[key], key
        assert "proxy_set_header X-SSL-Client-Verify $ssl_client_verify;" in locs[key], key


def test_the_plain_metrics_door_clears_every_proxy_header():
    body = _nginx_locations(NGINX_TEG)[("8080", "= /metrics")]
    for header in ("X-TEG-Proxy-Auth", "X-SSL-Client-Cert", "X-SSL-Client-Verify", "X-SSL-Client-S-DN"):
        assert re.search(rf'proxy_set_header {header}\s+"";', body), header
    assert "OPDIST-MARKER" not in body


def test_the_cross_teg_location_uses_the_socket():
    loc = NGINX_FED.split("location /api/v1/cross-teg/ {", 1)[1].split("\n    }", 1)[0]
    assert SOCKET_PASS in loc and "#OPDIST-MARKER# proxy_set_header X-TEG-Proxy-Auth" in loc


# ---- controls: each check refuses the shape it exists for -----------------------------------------------------------

def test_control_a_teg_port_is_seen():
    block = _block(COMPOSE, "teg-layer")
    with_port = COMPOSE.replace(block, block.replace("    restart: unless-stopped\n", '    restart: unless-stopped\n    ports:\n      - "127.0.0.1:12080:8080"\n', 1))
    assert _teg_publishes_a_port(with_port)


@pytest.mark.parametrize("old,new", [
    (SOCKET_PASS, "proxy_pass http://teg-layer:8080;"),
    (SOCKET_PASS, "set $upstream_teg cloud-op-x-teg; proxy_pass http://$upstream_teg:8080;"),
])
def test_control_a_tcp_upstream_is_seen(old, new):
    body = _uncommented(NGINX_FED.replace(old, new, 1))
    assert any(s in body for s in ("teg-layer:8080", "$upstream_teg"))


def test_control_a_fourth_service_mounting_the_socket_is_seen():
    reg = _block(COMPOSE, "registry")
    widened = COMPOSE.replace(reg, reg.replace("      - registry-appdata:/app/data\n", "      - registry-appdata:/app/data\n      - sock-teg:/sock/teg\n", 1))
    mounting = {svc for svc in _services(widened) if re.search(r"^      - sock-teg:/sock/teg\s*$", _block(widened, svc), re.M)}
    assert "registry" in mounting                                 # the check names a service that should not mount it
