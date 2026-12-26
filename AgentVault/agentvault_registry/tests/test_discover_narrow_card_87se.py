"""V0688 87-SE: what the discover statement carries of a card, pinned in its text (no database).

The statement used to carry each card whole through its sort, its price rule, its filters and its window, and every JSON path read
of that card unpacked it again (the plan test on a real Postgres, tests/test_discover_reads_each_card_once_87se_db.py, measures it;
CI has none, so this file keeps the rule in CI by what the SQL SAYS). Since V0688 the slim CTE unpacks a card once (the inner select
below `slim`), carries on a NARROW card under the old name `card_data` (only the keys that `base` and the filters read, and the
bond and enforcement entries of `extensions`), and the page statement joins the whole card back for the page's rows alone.

What can go wrong, and the check for each:

  - somebody adds a read of another key of `s.card_data` below `slim` (a new filter, a new sort): it would read NULL for every row,
    silently, because the narrow card does not carry the key. `test_every_read_below_slim_is_a_key_the_narrow_card_holds`.
  - somebody puts the whole card back into the slim row, or into the page's inner select (every row of the population again).
  - the population rule changed under the mirrors of GET /discover, which share it: `CARD_POPULATION_SQL` is the text it was.
  - a second copy of the statement appears elsewhere (a caller that keeps the old one).
"""
from __future__ import annotations

import re
from pathlib import Path

from agentvault_registry.routers import agent_cards as ac
from agentvault_registry.services import landing_selection as ls

SRC = Path(__file__).resolve().parents[1] / "src" / "agentvault_registry"
CARD_READ = re.compile(r"card_data")
PATH_READ = re.compile(r"card_data\s*(?:->>?|#>>?)\s*'([^']+)'")                       # card_data->'k', ->>'k', #>'{k,..}', #>>'{k,..}'
EXT_READ = re.compile(r"card_data::jsonb,\s*'\$\.(\w+)\[\*\]\s*\?\s*\(([^']*)\)'")       # jsonb_path_query_first(x.card_data::jsonb, '$.extensions[*] ? (@.uri == "..")')
URI = re.compile(r'@\.uri == \\?"([^"\\]+)\\?"')


def _below_slim(sql: str) -> str:
    """Everything after the slim CTE: `base` and what reads it."""
    head, sep, tail = sql.partition("\nbase AS (")
    assert sep, "the discover CTE no longer has a `base AS (`: find it before trusting this gate"
    return tail


def _reads(sql: str):
    """(keys read, extension uris read, unrecognised reads) of `card_data` in a SQL text, comments removed."""
    sql = "\n".join(line.split("--")[0] for line in sql.splitlines())
    keys, uris = set(), set()
    recognised = 0
    for m in PATH_READ.finditer(sql):
        recognised += 1
        keys.add(re.split(r"[{},\s]+", m.group(1).strip("{}"))[0])
    for m in EXT_READ.finditer(sql):
        recognised += 1
        keys.add(m.group(1))
        uris.update(URI.findall(m.group(2)))
    total = len(CARD_READ.findall(sql))
    return keys, uris, total - recognised


NARROW_KEYS = set(ac._NARROW_CARD_KEYS) | {"extensions"}


def _page(sort="ORDER BY id DESC", origin=""):
    return ac._discover_page_sql(ac._DISCOVER_SLIM_CTE, (), sort, origin)


def _texts_read_below_slim():
    out = {"base and what follows in the slim CTE": _below_slim(ac._DISCOVER_SLIM_CTE),
           "the facet select": ac._DISCOVER_FACET_SELECT, "the tag select": ac._DISCOVER_TAG_SELECT,
           "the landing join": ls.SETTLED_JOIN_SQL, "the landing select": ls.SETTLED_SELECT_SQL,
           "the relevance sort with a word": ac._DISCOVER_SORT_RELEVANCE_Q}
    out.update({f"the sort {k}": v for k, v in ac._DISCOVER_SORTS.items()})
    for keys in ((), ("quantum",), ("physical",), ("compute",), ("quantum", "physical", "compute")):
        out[f"the CTE with the extensions {keys}"] = _below_slim(ac._discover_cte_for(keys))
    for k, m, _f in ac._DISCOVER_EXTENSIONS:
        out[f"the {k} filters"], out[f"the {k} facets"] = m.SQL_FILTERS, m.SQL_FACETS
    return out


# ── 1. a read below slim is a read of a key the narrow card holds ──────────────────────────────────────────────────

def test_every_read_below_slim_is_a_key_the_narrow_card_holds():
    problems = []
    for where, sql in _texts_read_below_slim().items():
        keys, uris, unknown = _reads(sql)
        if keys - NARROW_KEYS:
            problems.append(f"{where}: reads the key(s) {sorted(keys - NARROW_KEYS)} of the card, the narrow card holds {sorted(NARROW_KEYS)}")
        if uris - set(ac._NARROW_CARD_EXTENSION_URIS):
            problems.append(f"{where}: reads the extension(s) {sorted(uris - set(ac._NARROW_CARD_EXTENSION_URIS))}, the narrow card keeps {list(ac._NARROW_CARD_EXTENSION_URIS)}")
        if unknown:
            problems.append(f"{where}: {unknown} read(s) of card_data in a form this gate does not know; teach it the form, never skip it")
    assert not problems, "\n".join(problems) + (
        "\nA key the narrow card lacks reads NULL for every row, silently. Add the key to routers/agent_cards._NARROW_CARD_KEYS (and its "
        "uri to _NARROW_CARD_EXTENSION_URIS for an extension), or read it from the page's whole card in _discover_page_sql.")


def test_the_check_can_fail_on_a_key_the_narrow_card_lacks_and_on_an_extension_it_does_not_keep():
    keys, _uris, unknown = _reads("WHERE (s.card_data->>'name') IS NOT NULL AND s.card_data#>>'{fees,settlement_currency}' = 'ECU'")
    assert keys == {"name", "fees"} and not unknown
    _k, uris, _u = _reads("jsonb_path_query_first(s.card_data::jsonb, '$.extensions[*] ? (@.uri == \"https://example.test/other\")')")
    assert uris == {"https://example.test/other"}
    _k, _u, unknown = _reads("WHERE jsonb_typeof(s.card_data) = 'object'")
    assert unknown == 1, "a read in a form the gate does not know must be counted, not passed"


def test_what_the_rule_reads_is_in_the_narrow_card_and_nothing_more_is_kept():
    """The keys the base CTE, the filters and the sorts read are all held (the pin above) and each key held is still read by something."""
    seen = set()
    for sql in _texts_read_below_slim().values():
        seen |= _reads(sql)[0]
    assert seen == NARROW_KEYS, f"the narrow card holds {sorted(NARROW_KEYS)} and the statement reads {sorted(seen)}: a key nobody reads is dead weight in every sort"


# ── 2. the whole card is not carried ───────────────────────────────────────────────────────────────────────────────

def _strip(sql: str) -> str:
    return "\n".join(line.split("--")[0] for line in sql.splitlines())


def test_the_slim_row_carries_the_narrow_card_and_the_card_is_unpacked_once():
    slim = _strip(ac._DISCOVER_SLIM_CTE.partition("\nbase AS (")[0])
    assert ac._NARROW_CARD_SQL in slim and "AS card_data" in slim
    assert not re.search(r"^\s*c\.card_data,\s*$", slim, re.M), "the slim row selects the whole card again"
    assert "c.card_data::jsonb || '{}'::jsonb AS card_data" in slim, "the one unpacked copy the statement reads is gone"
    assert re.search(r"OFFSET 0\s*\) c\b", slim), "the copy is not fenced (OFFSET 0): the planner inlines it into every read of it"
    assert slim.index("WHERE " + ac._CARD_POPULATION_CHEAP) < slim.index("OFFSET 0"), \
        "the part of the rule that reads no JSON must filter the cards before they are unpacked"


def test_the_narrow_card_keeps_absent_keys_absent_and_only_the_two_extensions():
    sql = ac._NARROW_CARD_SQL
    for k in ac._NARROW_CARD_KEYS:
        assert f"'{k}'" in sql
    assert "jsonb_each(c.card_data::jsonb)" in sql, "a key the card lacks must stay absent (jsonb_build_object would write a JSON null)"
    for uri in (ac._rb.BOND_EXTENSION_URI, ac._ep.ENFORCEMENT_EXTENSION_URI):
        assert f'@.uri == "{uri}"' in sql
    assert "jsonb_typeof(c.card_data::jsonb) = 'object'" in sql, "a card that is not an object must not make jsonb_each fail"


def test_an_empty_page_is_one_row_that_carries_the_facets_and_the_tags_in_the_same_pass():
    """The page statement answers a row whatever the page holds: a LEFT JOIN from a one-row table, the facets and the tags in the outer select."""
    plain = _strip(_page())
    assert "FROM (SELECT 1) one" in plain and re.search(r"LEFT JOIN \(\s*SELECT id,", plain)
    assert re.search(r"\) pg ON TRUE\s+LEFT JOIN agent_cards fc ON fc.id = pg.id", plain)
    outer = plain[:plain.index("FROM (SELECT 1) one")]
    assert "AS facets_json" in outer and "AS tags_json" in outer, "the facets and the tags must be in the OUTER select, which answers the row of an empty page"
    inner = plain[plain.index("LEFT JOIN (") : plain.index(") pg ON TRUE")]
    assert "facets_json" not in inner and "tags_json" not in inner
    served = _page_served()
    assert "AS quantum_facets_json" in served[:served.index("FROM (SELECT 1) one")], "an extension's facets ride the outer select too"


def _page_served():
    return _strip(ac._discover_page_sql(ac._discover_cte_for(("quantum", "physical", "compute")), ("quantum", "physical", "compute"), "ORDER BY id DESC", ""))


def test_the_page_cuts_to_the_page_before_it_joins_the_whole_card_back():
    sql = _page()
    plain = _strip(sql)
    end = plain.index(") pg")
    inner = plain[plain.rindex("SELECT id, agent_did, name, description", 0, end):end]      # the page's own inner select, not the slim CTE's
    assert "card_data" not in inner, "the page's inner select carries a card: every row of the population again"
    assert inner.index("COUNT(*) OVER ()") < inner.index("LIMIT :page_limit"), "the window must be in the inner select, over narrow rows"
    assert "ROW_NUMBER() OVER (ORDER BY id DESC) AS rn" in inner
    after = plain[plain.index(") pg"):]
    assert "JOIN agent_cards fc ON fc.id = pg.id" in after and "ORDER BY pg.rn" in after
    assert re.search(r"fc\.card_data::jsonb \|\| '\{\}'::jsonb AS card_data[^)]*OFFSET 0\) s\b", after), "the page's cards are not read once"
    assert re.search(r"SELECT pg\.\*,\s*fc\.card_data,", plain), "the payload must return the stored card, not a rebuilt one"


def test_the_effective_price_is_read_for_the_pages_rows_alone():
    assert "pricing_effective" not in ac._DISCOVER_SLIM_CTE
    assert ac._SQL_PRICING_EFFECTIVE in _page() and "AS pricing" in _page()
    assert ac._SQL_PRICING_EFFECTIVE in ac._ONE_CARD_PRICING_SQL, "the one-card statement reads the same price rule"


def test_every_sort_ends_on_the_card_id_and_the_window_carries_it_as_the_order():
    for name, order in ac._DISCOVER_SORTS.items():
        sql = _page(order)
        assert f"ROW_NUMBER() OVER ({order}) AS rn" in sql, name


def test_the_facets_name_their_origins_in_a_fixed_order_among_equal_counts():
    assert "ORDER BY f.count DESC, f.origin" in _page()


# ── 3. what is shared stays what it was ───────────────────────────────────────────────────────────────────────────

OLD_POPULATION_RULE = (
    "c.is_active = TRUE AND c.agent_did IS NOT NULL"
    " AND (CAST(:include_unlisted AS boolean) OR c.unlisted = FALSE)"
    " AND (CAST(:include_unbonded AS boolean) OR @@CARD_IS_BONDED@@)"
    " AND (CAST(:include_enforced AS boolean) OR NOT @@CARD_IS_ENFORCED@@)"
)


def test_the_population_rule_the_mirrors_of_get_discover_share_is_the_text_it_was():
    assert ac._CARD_POPULATION_TEMPLATE == OLD_POPULATION_RULE
    assert ac.CARD_POPULATION_SQL == ac._render_card_population(OLD_POPULATION_RULE)
    assert ac._CARD_POPULATION_TEMPLATE.startswith(ac._CARD_POPULATION_CHEAP)


def test_every_statement_built_from_the_slim_cte_is_built_in_agent_cards_and_nowhere_else():
    """The callers: the page (its facets, tags and extension facets ride it, an empty page included) and the landing candidates and
    pins take `_slim_cte` of the route; no other module builds a `WITH slim AS (` of its own (a copy would keep the old shape)."""
    owners = {}
    for path in SRC.rglob("*.py"):
        text = path.read_text()
        for needle in ("WITH slim AS", "_DISCOVER_SLIM_CTE", "_discover_cte_for", "_DISCOVER_FACET_SELECT", "_DISCOVER_TAG_SELECT", "_discover_page_sql"):
            if needle in text:
                owners.setdefault(needle, set()).add(str(path.relative_to(SRC)))
    assert owners and all(v == {"routers/agent_cards.py"} for v in owners.values()), owners
    route = (SRC / "routers" / "agent_cards.py").read_text()
    body = route[route.index("async def discover_agent_cards("):]
    uses = re.findall(r"_slim_cte\s*\+|\(_slim_cte,", body)
    assert len(uses) == 3, f"the route builds {len(uses)} statements from the slim CTE, the page and the landing candidates and pins are three: find the one that moved"
    assert "_slim_cte + _DISCOVER_FACET_SELECT" not in body and "_slim_cte + _DISCOVER_TAG_SELECT" not in body, \
        "an empty page reads its facets in a statement of its own again: each one runs the card pass once more"
    assert "FROM agent_cards c" not in body.replace("FROM agent_cards fc", ""), "the route holds a statement of its own over agent_cards"


# ── 4. JIT is off for the request's transaction, and for nothing longer ────────────────────────────────────────────

def test_jit_is_switched_off_for_the_requests_transaction_before_the_first_card_statement():
    route = (SRC / "routers" / "agent_cards.py").read_text()
    body = route[route.index("async def discover_agent_cards("):]
    assert 'await db.execute(text("SET LOCAL jit = off"))' in body
    assert body.index('SET LOCAL jit = off') < body.index("cand_rows = (await db.execute(") < body.index("answered = (await db.execute(page_sql"), \
        "the setting must come before the first statement that runs the card pass (the landing candidates, then the page)"
    assert not re.search(r"SET\s+(SESSION\s+)?jit\b", route, re.I), "a session-scoped SET jit outlives the request on a pooled connection"

