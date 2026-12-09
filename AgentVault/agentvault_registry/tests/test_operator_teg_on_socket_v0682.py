"""V0682 82-S4: an operator's TEG binds a unix socket shared with its two terminators, as a frame's TEG does since T2.

The operator bundle's TEG says so in its compose (GUNICORN_BIND: unix:/sock/teg/teg.sock), so it has no TCP listener
and no host port: nginx-teg and nginx-federation are its only doors. Three things in the registry follow:
  - the compose adapter publishes no TEG host port for such a template (it used to inject one when the template had
    no placeholder), and says why;
  - the registry dials the TEG's terminator by the service name `nginx-teg` (the name the operator's certificate
    carries), and the slug rule read that host as a frame called "nginx"; a name with no prefix is no slug;
  - the federation conf adapter says the cross-TEG location reaches the socket, instead of "the template moved".
RED on cut3 3ccdaaf61: the adapter injects a TEG port into a socket template, the slug reads "nginx", and the
federation adapter's note names no socket. The controls keep every older template's behaviour.
"""
from agentvault_registry.core.frame_slug import frame_slug
from agentvault_registry.core import operator_compose as oc
from agentvault_registry.core.operator_compose import adapt_federation_conf, adapt_operator_compose

# the shape of scripts/distribution/nginx-templates/docker-compose.operator.yml's port lines, with the TEG's bind
SOCKET_TEMPLATE = (
    "services:\n"
    "  nginx-federation:\n"
    "    image: nginx:1.30.5-alpine\n"
    "    container_name: ${REGISTRY_NAME:-operator}-nginx-federation\n"
    "    ports:\n"
    '      - "12443:8443"\n'
    "  registry:\n"
    "    image: ${IMAGES_PREFIX:-images.theprotocol.cloud}/registry:${VERSION:-stable}\n"
    "    ports:\n"
    '      - "127.0.0.1:12000:8000"\n'
    "  teg-layer:\n"
    "    image: ${IMAGES_PREFIX:-images.theprotocol.cloud}/teg-layer:${VERSION:-stable}\n"
    "    container_name: ${REGISTRY_NAME:-operator}-teg\n"
    "    restart: unless-stopped\n"
    "    environment:\n"
    "      GUNICORN_BIND: unix:/sock/teg/teg.sock\n"
    "    volumes:\n"
    "      - sock-teg:/sock/teg\n"
)
BIND = "      GUNICORN_BIND: unix:/sock/teg/teg.sock\n"


def _adapt(text, **over):
    kw = dict(safe="harborop", domain="harborop.op.example", reg_port=31600, fed_port=31643, teg_port=31680,
              worker_count=4, identity_network="harbor_identity")
    kw.update(over)
    return adapt_operator_compose(text, **kw)


def _teg_block(text):
    return text.split("  teg-layer:\n", 1)[1]


def test_a_teg_that_binds_a_socket_gets_no_host_port():
    out, notes = _adapt(SOCKET_TEMPLATE)
    assert ":8080" not in out and "31680" not in out, _teg_block(out)
    assert "    ports:" not in _teg_block(out)
    assert any("binds a unix socket" in n for n in notes), notes
    assert not any("could not inject teg-layer ports" in n for n in notes), notes
    assert '"31643:8443"' in out and '"31600:8000"' in out                    # the other two ports as always


def test_a_bind_address_does_not_bring_the_port_back():
    out, _ = _adapt(SOCKET_TEMPLATE, bind_address="172.17.0.1")
    assert ":8080" not in out and '"172.17.0.1:31600:8000"' in out


def test_a_quoted_socket_bind_counts():
    text = SOCKET_TEMPLATE.replace(BIND, '      GUNICORN_BIND: "unix:/sock/teg/teg.sock"\n')
    assert oc.teg_binds_socket(text)
    assert ":8080" not in _adapt(text)[0]


def test_a_socket_template_that_still_carries_the_placeholder_says_so():
    text = SOCKET_TEMPLATE.replace("    restart: unless-stopped\n", '    restart: unless-stopped\n    ports:\n      - "127.0.0.1:12080:8080"\n', 1)
    out, notes = _adapt(text)
    assert "31680" not in out
    assert any("still carries a TEG port placeholder" in n for n in notes), notes


def test_control_a_tcp_bind_keeps_the_injected_port():
    out, notes = _adapt(SOCKET_TEMPLATE.replace(BIND, "      GUNICORN_BIND: 0.0.0.0:8080\n"))
    assert '      - "31680:8080"\n' in out, notes


def test_control_no_bind_at_all_keeps_the_injected_port():
    out, _ = _adapt(SOCKET_TEMPLATE.replace(BIND, ""))
    assert '      - "31680:8080"\n' in out


def test_control_a_socket_bind_on_another_service_does_not_count():
    text = SOCKET_TEMPLATE.replace(BIND, "").replace(
        '      - "127.0.0.1:12000:8000"\n', '      - "127.0.0.1:12000:8000"\n    environment:\n' + BIND, 1)
    assert '      - "31680:8080"\n' in _adapt(text)[0]


def test_control_a_commented_bind_does_not_count():
    text = SOCKET_TEMPLATE.replace(BIND, "      # GUNICORN_BIND: unix:/sock/teg/teg.sock\n")
    assert '      - "31680:8080"\n' in _adapt(text)[0]


# ---- the slug rule ----------------------------------------------------------------------------------------------

def test_the_operators_terminator_name_is_no_slug():
    assert frame_slug({"TEG_LAYER_URL": "https://nginx-teg:8443", "REGISTRY_NAME": "cloud-op-amsterdam"}) == "cloud-op-amsterdam"
    assert frame_slug({"TEG_LAYER_URL": "https://nginx-teg:8443/", "REGISTRY_NAME": "Harbor Op"}) == "harbor-op"


def test_control_a_frames_terminator_still_names_its_slug():
    assert frame_slug({"TEG_LAYER_URL": "https://lantern-nginx-teg:8443", "REGISTRY_NAME": "Lantern Cooperative"}) == "lantern"
    assert frame_slug({"TEG_LAYER_URL": "http://eu-teg:8080", "REGISTRY_NAME": "EU"}) == "eu"
    assert frame_slug({"TEG_LAYER_URL": "http://teg-layer:8080", "REGISTRY_NAME": "cloud-op-amsterdam"}) == "cloud-op-amsterdam"


# ---- the federation conf ----------------------------------------------------------------------------------------

SOCKET_FED_CONF = (
    "server {\n"
    "    server_name nginx-federation;\n"
    "    location /api/v1/cross-teg/ {\n"
    "        proxy_pass http://unix:/sock/teg/teg.sock:;\n"
    "        proxy_set_header Host              $host;\n"
    "    }\n"
    "}\n"
)


def test_the_federation_adapter_says_the_cross_teg_location_reaches_the_socket():
    out, notes = adapt_federation_conf(SOCKET_FED_CONF, safe="harborop", domain="harborop.op.example")
    assert "proxy_pass http://unix:/sock/teg/teg.sock:;" in out and "cloud-op-harborop-teg" not in out
    assert any("reaches the TEG's unix socket" in n for n in notes), notes
    assert not any("the template moved" in n for n in notes), notes
    assert "server_name nginx-federation harborop.op.example _;" in out


def test_control_an_older_conf_still_names_this_operators_teg():
    conf = SOCKET_FED_CONF.replace("        proxy_pass http://unix:/sock/teg/teg.sock:;\n",
                                   "        set $upstream_teg teg-layer;\n        proxy_pass http://$upstream_teg:8080;\n")
    out, notes = adapt_federation_conf(conf, safe="harborop", domain="harborop.op.example")
    assert "set $upstream_teg cloud-op-harborop-teg;" in out
    assert not any("unix socket" in n for n in notes), notes
