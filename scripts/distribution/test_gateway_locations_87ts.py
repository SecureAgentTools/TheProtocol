"""87-TS (V0687): a gateway location that hands a call to an app must hand it the caller's certificate.

A terminator that verifies client certificates (`ssl_verify_client`) vouches for who the caller is by forwarding the certificate
(X-SSL-Client-Cert) beside its marker. The ledger's partner fence (core/partner_fence.py) judges that certificate before any route runs; a location
that proxies to the ledger WITHOUT it leaves the fence nothing to judge, so a frame of a partner root passes it (measured 2026-12-20 on V0686:
GET /metrics and GET /health of the partner network's ledger answered a certificate of the other network).

The test reads every template and gateway file in the repo that carries `ssl_verify_client`, takes each `server` block that verifies clients and
each `location` in it that has a `proxy_pass`, and fails when the location does not send `X-SSL-Client-Cert $ssl_client...`. The exceptions are named
here, one by one, each with its reason; an exception that no longer matches anything fails too (a stale list is a hole).
"""
import fnmatch
import os
import re

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SKIP_DIRS = {"node_modules", ".git", "sessionlogs2026", "scratchpad", "AgentVault"}

# (file pattern, location header, reason). The location header is the text after `location`, as written in the file.
EXCEPTIONS = (
    ("nginx/nginx-federation-*.conf", "location /health",
     "the retired network's gateway files (Frames A, B and C, retired 2026-09 and never rebuilt): no treaty network is rendered from them"),
    ("templates/frame-test/nginx-event-store-frame-test.conf.tmpl", "location /health",
     "the event store's gateway accepts no certificate of another network: its client bundle is its own network's (measured 2026-12-20: a partner "
     "certificate is refused at the handshake, 400 The SSL certificate error, on every route)"),
    ("templates/frame-test/nginx-event-store-frame-test.conf.tmpl", "location = /metrics",
     "the same handshake: the event store's gateway refuses a certificate of another network before any location"),
    ("templates/frame-test/nginx-auditor-frame-test.conf.tmpl", "location = /metrics",
     "the auditor's gateway sits on the auditor's own network and not on sandbox-federation-identity, and its client bundle is its own network's: "
     "a partner reaches neither"),
    ("templates/frame-test/nginx-ntfy-frame-test.conf.tmpl", "location /",
     "ntfy is not an app of ours and holds no federation identity; its gateway sits on its own network, not on sandbox-federation-identity"),
    ("templates/frame-test/vhosts/es.conf.tmpl", "location /ws",
     "a lasting exception (session-lead, 2026-12-20): the event store's live connection reads no header and no certificate, only its own token; a "
     "caller without one is public and gets the public stream (agentvault-event-store routers/websocket.py, websocket_endpoint), so a certificate "
     "forwarded here would decide nothing"),
)


def _strip(text):
    return re.sub(r"#[^\n]*", "", text)


def _blocks(text, keyword):
    out = []
    for m in re.finditer(r"(?m)^\s*(%s\b[^{;]*)\{" % keyword, text):
        i, depth = m.end(), 1
        while depth and i < len(text):
            depth += (text[i] == "{") - (text[i] == "}")
            i += 1
        out.append((m.group(1).strip(), text[m.end():i - 1]))
    return out


def gateway_files(root=ROOT):
    found = []
    for base, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for n in names:
            if n.endswith((".conf", ".tmpl", ".template")):
                p = os.path.join(base, n)
                try:
                    if "ssl_verify_client" in open(p, errors="ignore").read():
                        found.append(os.path.relpath(p, root))
                except OSError:
                    pass
    return sorted(found)


def locations_without_the_certificate(text):
    """[location header, ...] of the proxying locations of verifying servers that do not forward the caller's certificate."""
    bad = []
    for _h, server in _blocks(_strip(text), "server"):
        if "ssl_verify_client" not in server or re.search(r"ssl_verify_client\s+off", server):
            continue
        for lh, body in _blocks(server, "location"):
            if "proxy_pass" in body and not re.search(r"proxy_set_header\s+X-SSL-Client-Cert\s+\$ssl_client", body):
                bad.append(lh)
    return bad


def _excepted(path, loc):
    return [e for e in EXCEPTIONS if fnmatch.fnmatch(path, e[0]) and loc == e[1]]


def findings(root=ROOT):
    return [(p, loc) for p in gateway_files(root) for loc in locations_without_the_certificate(open(os.path.join(root, p), errors="ignore").read())
            if not _excepted(p, loc)]


def test_every_proxying_location_of_a_verifying_gateway_forwards_the_certificate():
    assert findings() == [], "a location hands a call to an app without the caller's certificate: " + repr(findings())


def test_every_exception_still_matches_a_location():
    live = {(p, loc) for p in gateway_files() for loc in locations_without_the_certificate(open(os.path.join(ROOT, p), errors="ignore").read())}
    stale = [e for e in EXCEPTIONS if not any(fnmatch.fnmatch(p, e[0]) and loc == e[1] for p, loc in live)]
    assert stale == [], "exceptions that match nothing any more: " + repr([(e[0], e[1]) for e in stale])


def test_every_exception_has_a_reason():
    assert all(len(e[2]) > 40 for e in EXCEPTIONS)


@pytest.mark.parametrize("path", ["templates/frame-test/nginx-teg-frame-test.conf.tmpl", "scripts/deploy/nginx-teg.operator.conf",
                                  "scripts/distribution/nginx-templates/nginx-teg.conf"])
def test_the_ledger_gateways_send_the_certificate_on_health(path):
    text = open(os.path.join(ROOT, path)).read()
    assert "location /health" in text and locations_without_the_certificate(text) == [], path


def test_the_frame_template_sends_it_on_metrics_too():
    text = open(os.path.join(ROOT, "templates/frame-test/nginx-teg-frame-test.conf.tmpl")).read()
    assert "location = /metrics" in text and "location = /metrics" not in locations_without_the_certificate(text)


# -- the control: one line taken out, the test is red ----------------------------------------------------------------------------------------
def test_control_a_health_location_without_the_certificate_is_found():
    for path in ("templates/frame-test/nginx-teg-frame-test.conf.tmpl", "scripts/distribution/nginx-templates/nginx-teg.conf"):
        text = open(os.path.join(ROOT, path)).read()
        lines = text.splitlines(keepends=True)
        out, in_health, cut = [], False, 0
        for ln in lines:
            if re.match(r"\s*location /health\s*\{", ln) and "return 200" not in ln:
                in_health = True
            if in_health and "X-SSL-Client-Cert" in ln and not ln.lstrip().startswith("#"):
                cut += 1
                continue                                   # the one line taken out
            if in_health and ln.strip() == "}":
                in_health = False
            out.append(ln)
        assert cut >= 1, f"{path}: no certificate line found to take out"
        assert "location /health" in locations_without_the_certificate("".join(out)), path


def test_control_a_location_with_return_is_not_judged_and_a_non_verifying_server_is_skipped():
    plain = "server {\n listen 8080;\n location /health {\n proxy_pass http://x;\n }\n}\n"
    assert locations_without_the_certificate(plain) == []
    ret = "server {\n ssl_verify_client on;\n location / {\n return 404;\n }\n}\n"
    assert locations_without_the_certificate(ret) == []
    bad = "server {\n ssl_verify_client on;\n location /x {\n proxy_pass http://x;\n }\n}\n"
    assert locations_without_the_certificate(bad) == ["location /x"]
    good = bad.replace("proxy_pass http://x;", "proxy_pass http://x;\n proxy_set_header X-SSL-Client-Cert $ssl_client_escaped_cert;")
    assert locations_without_the_certificate(good) == []
