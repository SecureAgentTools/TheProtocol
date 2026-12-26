"""87-TS: the header-name logging of the partner network's gateways. Names only, never a value; the committed files are what the module renders;
the reader finds a credential name for one caller and not for another. No docker here (the real-nginx proof is `treaty_names.py --selftest`)."""
import json
import os
import re

import pytest

import treaty_names as tn

HERE = os.path.dirname(os.path.abspath(__file__))
DIR = os.path.join(HERE, "treaty_suite_names")


@pytest.mark.parametrize("gw", tn.GATEWAYS)
def test_the_committed_file_is_what_the_module_renders(gw):
    assert open(os.path.join(DIR, f"{gw}.conf")).read() == tn.render(gw)


def test_no_value_is_ever_a_log_variable():
    for gw in tn.GATEWAYS:
        text = tn.render(gw)
        log = text[text.index("log_format"):]
        assert "$http_" not in log, "a header's own variable would put its value in the log"
        for v in ("$request_uri", "$args", "$query_string", "$request ", "$request_body", "$http_cookie"):
            assert v not in log, f"{v} would put a value or an argument in the log"
        for src in re.findall(r"map (\$http_\w+) ", text):          # the header's variable is only ever a map's source
            assert text.count(src) == 1
        for m in re.finditer(r'map \$http_\w+ \$(\w+) \{ default "([^"]+)"; "" "-"; \}', text):
            assert m.group(2) != "$" and "$" not in m.group(2)       # the map's output is a constant name


def test_one_map_per_name_and_the_log_names_them_all_in_order():
    text = tn.render("federation")
    assert text.count("\nmap ") + text.startswith("map ") == len(tn.NAMES)
    fields = re.search(r'"names":"([^"]+)"', text).group(1).split()
    assert fields == ["$" + tn.var_of(n) for n, _g in tn.NAMES]


def test_the_first_five_are_the_credentials_the_order_names():
    assert tn.CREDENTIAL_NAMES == ("X-Federation-License", "X-Federation-Secret", "X-Federation-SPIFFE-ID", "X-AVTP-System-Key", "X-Internal-Key")
    for n in ("Authorization", "X-API-Key", "Cookie"):
        assert n in [x for x, _g in tn.NAMES]


def _line(names, client="CN=alpha", remote="172.16.144.1", gw="federation", issuer="C=US,O=SPIFFE,serialNumber=111"):
    cells = ["-"] * len(tn.NAMES)
    for n in names:
        cells[[x for x, _g in tn.NAMES].index(n)] = n
    return json.dumps({"tsn": "87-TS", "gw": gw, "time": "t", "status": 403, "method": "GET", "uri": "/x", "remote": remote, "client": client,
                       "issuer": issuer, "names": " ".join(cells)})


def test_the_reader_finds_the_names_that_arrived_and_skips_other_lines():
    lines = ['172.16.144.1 - - [20/Dec/2026] "GET / HTTP/1.1" 200 5 "-" "x" "-"', "nginx: [notice] start", _line(["X-Internal-Key", "Cookie"])]
    parsed = tn.read(lines)
    assert len(parsed) == 1 and parsed[0]["names"] == ["X-Internal-Key", "Cookie"]
    assert tn.parse_line('{"tsn":"87-TS","names":"too short"}') is None
    assert tn.parse_line(_line([]).replace("}", "", 1)) is None


def test_a_credential_name_from_the_caller_is_found_and_one_from_somebody_else_is_not():
    parsed = tn.read([_line(["X-Federation-Secret"], client="CN=alpha"), _line(["X-Federation-Secret"], client="CN=beta"), _line(["Cookie"], client="CN=alpha")])
    hit = tn.credentials_in(parsed, client_part="alpha")
    assert len(hit) == 1 and hit[0]["credential_names"] == ["X-Federation-Secret"]
    assert tn.credentials_in(parsed, client_part="gamma") == []
    assert tn.credentials_in(tn.read([_line(["Cookie"])]), client_part="alpha") == []        # a non-credential name is not one


def test_a_log_with_a_name_left_out_of_the_list_cannot_show_it():
    short = tuple(x for x in tn.NAMES if x[0] != "X-Internal-Key")
    text = tn.render("teg", short)
    assert "x_internal_key" not in text
    assert len(re.search(r'"names":"([^"]+)"', text).group(1).split()) == len(short)


def test_an_unknown_gateway_is_refused():
    with pytest.raises(ValueError):
        tn.render("nginx-auditor")


def test_a_line_is_the_callers_by_the_issuer_of_its_certificate_not_by_the_subject_every_svid_shares():
    a, b = "C=US,O=SPIFFE,serialNumber=111", "C=US,O=SPIFFE,serialNumber=222"
    parsed = tn.read([_line(["X-Internal-Key"], client="C=US,O=SPIRE", issuer=a), _line(["X-Internal-Key"], client="C=US,O=SPIRE", issuer=b),
                      _line(["Cookie"], client="C=US,O=SPIRE", issuer=a)])
    assert len(tn.credentials_in(parsed, issuers=(a,))) == 1 and tn.credentials_in(parsed, issuers=(a,))[0]["issuer"] == a
    assert len(tn.credentials_in(parsed, issuers=(a, b))) == 2
    assert tn.credentials_in(parsed, issuers=("C=US,O=SPIFFE,serialNumber=333",)) == []
    assert len(tn.credentials_in(parsed)) == 2                                   # no limit: every credential line
    assert tn.credentials_in(parsed, remotes=("1.2.3.4",)) == []
    parsed2 = tn.read([_line(["X-Federation-License"], remote="172.16.94.10")])
    assert len(tn.credentials_in(parsed2, remotes=("172.16.94.10",))) == 1


def test_the_log_line_carries_the_issuer_field():
    for gw in tn.GATEWAYS:
        assert '"issuer":"$ssl_client_i_dn"' in tn.render(gw)
