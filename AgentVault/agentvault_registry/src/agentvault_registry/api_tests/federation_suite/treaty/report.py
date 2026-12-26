"""The report of a treaty suite run: one page, the counts first, then every failure with what was expected and what came
(87-TS, section 9 of the order). A check that could not be measured is never counted as passed, and the exit code is 0 only when
nothing failed and nothing was left unmeasured."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List

PASSED, REFUSED_AS_EXPECTED, ONE_NETWORK, FAILED, NOT_MEASURED = "passed", "refused_as_expected", "one_network", "failed", "not_measured"
OUTCOMES = (PASSED, REFUSED_AS_EXPECTED, ONE_NETWORK, FAILED, NOT_MEASURED)
# the count lines, in the order they are printed: a passed check is counted under its mark
COUNT_KEYS = ("works", "own", "refused_as_expected", "one_network", "failed", "not_measured")


# What may never stand in a result (it is stored by the tester and copied into hand-ins): a credential's value. Each shape keeps its prefix (apt_, eyJ, Bearer,
# the key's name) and says it was masked, so a reader can still tell which kind of value the answer held.
_SECRET_SHAPES = (
    re.compile(r"\b(apt_|avreg_|att_|dpt_)([A-Za-z0-9_\-]*)"),                                   # a payment token, an API key, a capability token, an image pull token
    re.compile(r"\b(eyJ)([A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}(?:\.[A-Za-z0-9_\-]*)?)"),           # a JWT or a signed document in compact form
    re.compile(r"\b([Bb]earer )([A-Za-z0-9_\-\.=]{12,})"),
    re.compile(r"(\"(?:token|access_token|refresh_token|id_token|client_secret|plain_api_key|api_key|password|secret|bootstrap_token|private_key)\"\s*:\s*\")"
               r"([^\"]*)"),                                                                        # a value under a key that names a secret (also one cut off by a length limit)
)


def mask_secrets(text: Any) -> Any:
    """`text` with every credential value shaped like one of the above replaced by its prefix and [masked]; anything that is not a
    string is returned as it is."""
    if not isinstance(text, str) or not text:
        return text

    def one(m: "re.Match[str]") -> str:
        head, tail = m.group(1), m.group(2)
        return m.group(0) if (not tail or tail.endswith("[masked]")) else f"{head}...[masked]"
    for shape in _SECRET_SHAPES:
        text = shape.sub(one, text)
    return text


def _mask_value(v: Any) -> Any:
    if isinstance(v, str):
        return mask_secrets(v)
    if isinstance(v, dict):
        return {k: _mask_value(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return type(v)(_mask_value(x) for x in v)
    return v


@dataclass
class Verdict:
    id: str                      # a check ("category/name"), a refused row, a door, an arrival, a table
    kind: str                    # check | row | door | arrival | stay | control
    outcome: str                 # one of OUTCOMES
    mark: str = ""               # the check's mark where it has one
    expected: str = ""
    got: str = ""
    reason: str = ""
    extra: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.expected, self.got, self.reason = mask_secrets(self.expected), mask_secrets(self.got), mask_secrets(self.reason)
        self.extra = _mask_value(self.extra)

    def count_key(self) -> str:
        if self.outcome == PASSED:
            return self.mark if self.mark in ("works", "own") else "works"
        return {REFUSED_AS_EXPECTED: "refused_as_expected", ONE_NETWORK: "one_network", FAILED: "failed", NOT_MEASURED: "not_measured"}[self.outcome]

    def as_dict(self) -> Dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "outcome": self.outcome, "mark": self.mark, "expected": self.expected,
                "got": self.got, "reason": self.reason, **({"extra": self.extra} if self.extra else {})}


DATA = "data"        # a verdict of this kind carries what the host needs from the run (the fixtures' values): it is not a check and is never counted


def checks_of(verdicts: Iterable[Verdict]) -> List[Verdict]:
    return [v for v in verdicts if v.kind != DATA]


def counts(verdicts: Iterable[Verdict]) -> Dict[str, int]:
    out = {k: 0 for k in COUNT_KEYS}
    for v in checks_of(verdicts):
        out[v.count_key()] += 1
    return out


def exit_code(verdicts: Iterable[Verdict]) -> int:
    c = counts(verdicts)
    return 0 if c["failed"] == 0 and c["not_measured"] == 0 else 1


def _one_line(s: Any, n: int = 420) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 3] + "..."


def render(verdicts: List[Verdict], *, header: Dict[str, str], problems: Dict[str, List[str]] = None) -> str:
    """The one page. `header` says which two registries, which relation and which treaty were read."""
    c = counts(verdicts)
    lines = ["TREATY SUITE: the federation suite between two networks", ""]
    for k, v in header.items():
        lines.append(f"{k}: {v}")
    lines += ["",
              f"works {c['works']} | own {c['own']} | refused as expected {c['refused_as_expected']} | one_network {c['one_network']} | "
              f"FAILED {c['failed']} | NOT MEASURED {c['not_measured']}",
              "(works: crosses the border and is open under a treaty; own: reads what each registry says about itself; "
              "a check that could not be measured is never counted as passed)", ""]
    problems = problems or {}
    for name, label in (("unmarked", "a check that uses both sides and has no mark (the run is red until it has one)"),
                        ("unknown", "a mark that names no registered check"), ("invalid", "a mark outside the five, or with no reason")):
        if problems.get(name):
            lines.append(f"MARKS: {label}:")
            lines += [f"  - {x}" for x in problems[name]]
            lines.append("")
    failed = [v for v in verdicts if v.outcome == FAILED]
    if failed:
        lines.append(f"FAILURES ({len(failed)}), each with what was expected and what came:")
        for v in failed:
            lines.append(f"  - [{v.kind}] {v.id}" + (f" (mark {v.mark})" if v.mark else ""))
            lines.append(f"      expected: {_one_line(v.expected)}")
            lines.append(f"      came:     {_one_line(v.got)}")
        lines.append("")
    nm = [v for v in verdicts if v.outcome == NOT_MEASURED]
    if nm:
        lines.append(f"NOT MEASURED ({len(nm)}), each by name:")
        lines += [f"  - [{v.kind}] {v.id}: {_one_line(v.reason or v.got, 260)}" for v in nm]
        lines.append("")
    lines.append(f"exit code {exit_code(verdicts)}")
    return "\n".join(lines) + "\n"
