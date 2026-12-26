"""The rules of the proxy's OPC UA source and sink that no setting lifts.

Nothing here talks to a machine and nothing here imports an OPC UA library: it is the plain logic the spec check, the
source and the sink share, so that one place says what is refused.

THE BOUNDARY (the design's section 0, word for word in spirit): the proxy works on the mission and money clock, seconds
to hours. A machine's control loops (motion, force, the safety PLC, the emergency stop) run on the machine at their own
rate and never wait for anything here. Nothing in this package is a control loop and nothing in it is a safety function;
the only thing it ever sends toward a machine is an ADVISORY request to park, which the machine's own controller may
refuse.

THE CONNECTION: signed and encrypted only.

* A security policy is one of POLICIES. `None`, the policies built on SHA-1 (`Basic128Rsa15`, `Basic256`) and every
  name this list does not hold are refused; the mode is `SignAndEncrypt`, the only one allowed.
* An anonymous session is refused: the session is opened by a user name and password, or by the client certificate.
* The server's certificate is pinned: the recipe names the file (or the named list of files) it is accepted under. There
  is no "accept any certificate" and no setting that trusts a server on first sight.
* Our own key is a handle that signs and decrypts (see keys.py), never text.

THE DENY LIST: a node that belongs to a safety controller, and motion set points, are never subscribed to and never
written, whatever the recipe says. The recipe's own list of nodes is the first gate; this list is the second, and it
can only grow: `deny` in a recipe adds patterns, nothing takes one away. It is matched on the node's id as written, its
name in the recipe, its namespace, and (at connect time, in the source) its browse name, its type and its parents.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

MODE = "SignAndEncrypt"

# the policies the proxy speaks, and the name asyncua gives each class
POLICIES: Dict[str, str] = {
    "Basic256Sha256": "SecurityPolicyBasic256Sha256",
    "Aes128_Sha256_RsaOaep": "SecurityPolicyAes128Sha256RsaOaep",
    "Aes256_Sha256_RsaPss": "SecurityPolicyAes256Sha256RsaPss",
}

# a policy named by an operator that is refused, with the reason the message gives
REFUSED_POLICIES: Dict[str, str] = {
    "None": "it signs nothing and encrypts nothing",
    "Basic128Rsa15": "it is built on SHA-1 and RSA 1.5 and the OPC Foundation has deprecated it",
    "Basic256": "it is built on SHA-1 and the OPC Foundation has deprecated it",
}

RSA_BITS = (2048, 4096)          # the key sizes the policies above take (RSA 2048 to 4096)


# ── node ids ───────────────────────────────────────────────────────────────

_NODE = re.compile(r"^(?:ns=(?P<ns>\d{1,5})|nsu=(?P<nsu>[^;]+));(?P<kind>[isgb])=(?P<ident>.+)$")


@dataclass(frozen=True)
class NodeRef:
    """A node id as a recipe writes it: `ns=2;s=Press1.State`, or with the namespace URI (`nsu=urn:plant:press;s=...`),
    which survives a server that numbers its namespaces differently after a restart. A recipe that names a node by
    index only is read as written: the index is the server's own at that moment."""
    text: str
    ns_index: Optional[int]
    ns_uri: Optional[str]
    kind: str                    # i (numeric), s (string), g (guid), b (opaque)
    ident: str

    def __str__(self) -> str:
        return self.text


def parse_node(text: Any) -> NodeRef:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("a node id is text such as ns=2;s=Press1.State or nsu=urn:plant:press;s=Press1.State")
    t = text.strip()
    m = _NODE.match(t)
    if m is None:
        raise ValueError(f"{t!r} is not a node id: write ns=<index>;<i|s|g|b>=<identifier> or nsu=<namespace URI>;<i|s|g|b>=<identifier> "
                         "(a node without a namespace is not taken: ns=0 names the standard ones)")
    kind, ident = m.group("kind"), m.group("ident")
    if kind == "i" and not ident.isdigit():
        raise ValueError(f"{t!r}: a numeric identifier (i=) is a whole number")
    return NodeRef(text=t, ns_index=int(m.group("ns")) if m.group("ns") is not None else None,
                   ns_uri=m.group("nsu"), kind=kind, ident=ident)


# ── the deny list ──────────────────────────────────────────────────────────

# (label, pattern): matched, case-insensitively, anywhere in the node id as written, its name in the recipe, and (at connect
# time) its browse name, its type's name and its parents' names. A new pattern is a line here and a line in the test.
_SAFETY = [
    ("safety", r"safety|sicherheit|safe[-_ ]?(?:stop|torque|speed|limit|state|input|output|io|plc|position|brake|direction|operating)"),
    ("emergency stop", r"(?<![a-z])e[-_ ]?stop|emergency|not[-_ ]?aus|nothalt|(?<![a-z])not[-_ ]?halt"),
    ("safety function", r"(?<![a-z0-9])(?:sto|ss[12]|sls|sdi|slp|sos|sbc|sil[1-4]|f[-_ ]?(?:cpu|di|do|io))(?![a-z0-9])"),
    ("fail-safe", r"fail[-_ ]?safe|failsafe"),
    ("light curtain", r"light[-_ ]?curtain|light[-_ ]?grid|lichtvorhang|lichtgitter|safety[-_ ]?scanner|laser[-_ ]?scanner"),
    ("two-hand control", r"two[-_ ]?hand|zweihand"),
    ("enabling device", r"enabling[-_ ]?(?:device|switch)|zustimmtaster|zustimmschalter|zustimmungsschalter"),
    ("safety door", r"safety[-_ ]?door|schutz[-_ ]?t(?:ü|ue)r|door[-_ ]?lock|interlock"),
]
_MOTION = [
    ("motion set point", r"set[-_ ]?point|setpoint|sollwert|sollposition|solldrehzahl"),
    ("motion target", r"target[-_ ]?(?:pos(?:ition)?|speed|velocity|torque|accel(?:eration)?|angle)"),
    ("motion command", r"cmd[-_ ]?vel|velocity[-_ ]?(?:command|cmd)|(?:axis|torque|speed|position|motion|drive)[-_ ]?(?:command|cmd)"),
    ("jog or move", r"(?<![a-z0-9])jog|move[-_ ]?(?:abs|rel|to|velocity|additive)|mc_(?:move|halt|jog|power|home|velocity)"),
    ("override", r"override"),            # a speed, feed or spindle override is a command to a drive; any "override" is left alone
]
# CamelCase cannot be seen by a case-blind pattern ("ProgramEStop": the E follows a letter), so the capitals are read as written
# ("PLd" is a performance level and "PLC" a controller: only the lower-case letter is a level)
_CASED = [("emergency stop", r"E[-_ ]?(?:Stop|STOP)"), ("emergency stop", r"[a-z0-9]Not[-_ ]?Halt"), ("safety function", r"[a-z0-9]STO(?![A-Za-z0-9])"),
          ("safety function", r"(?<![A-Za-z0-9])PL[a-e](?![A-Za-z0-9])"), ("safety", r"Safe(?=[A-Z])|[a-z]Safety")]
DENY_PATTERNS: Tuple[Tuple[str, "re.Pattern[str]"], ...] = tuple(
    [(label, re.compile(pattern, re.IGNORECASE)) for label, pattern in _SAFETY + _MOTION]
    + [(label, re.compile(pattern)) for label, pattern in _CASED])

# What a PARK REQUEST never writes: a park request is a flag, a code or a text, never a number a drive follows. These names
# are refused for a node the sink writes and a method it calls (the identifier, not the namespace's URI), on top of the deny
# list above. A node that says it is a Float or a Double is refused too (the sink reads the data type when it connects).
# "FeedHoldRequest", "VorschubHalt" (the German feed hold) and "ParkPositionRequest" are not on it: they name a request, not a speed.
_WRITE_REFUSED = [("speed, feed, torque or force", r"speed|velocity|feed[-_ ]?rate|torque|(?<!en)(?<!in)force|rpm|drehzahl|"
                                                    r"geschwindigkeit|vorschub(?![-_ ]?halt)|drehmoment")]
WRITE_PATTERNS: Tuple[Tuple[str, "re.Pattern[str]"], ...] = tuple(
    (label, re.compile(pattern, re.IGNORECASE)) for label, pattern in _WRITE_REFUSED)
WRITE_REFUSED_TYPES = ("Float", "Double")


def write_name_reason(*texts: Optional[str]) -> Optional[str]:
    """Why a park request may not write or call this, by its name (a speed, a feed rate, a torque, a force), or None."""
    for text in texts:
        if not text:
            continue
        for label, pat in WRITE_PATTERNS:
            if pat.search(text):
                return (f"it names a {label} ({text!r}): a park request is a flag, a code or a text, "
                        "never a number a drive follows")
    return None


def write_type_reason(data_type: Optional[str]) -> Optional[str]:
    if data_type in WRITE_REFUSED_TYPES:
        return (f"its data type is {data_type}: a park request is a flag, a code or a text, never a number with a fraction "
                "(a set point)")
    return None


# a namespace URI that belongs to OPC UA Safety (OPC 10000-15) or names itself a safety namespace
_SAFETY_NAMESPACE = re.compile(r"opcfoundation\.org/ua/safety|opcuasafety|opc[-_ ]?ua[-_ ]?safety|safety", re.IGNORECASE)
# the types of OPC UA Safety (Part 15): the provider and consumer types, the safety data types and their kin
_SAFETY_TYPE = re.compile(r"^(?:safety|sicherheit)|^(?:safe)(?:Provider|Consumer|Communication|Data|Parameter|Configuration)",
                          re.IGNORECASE)


def deny_reason(*texts: Optional[str], extra: Sequence["re.Pattern[str]"] = ()) -> Optional[str]:
    """Why a node must never be read or written, from any of the texts that name it (id as written, name, browse name,
    the names of its type and parents), or None. `extra` is the site's own list."""
    for text in texts:
        if not text:
            continue
        for label, pat in DENY_PATTERNS:
            if pat.search(text):
                return f"it names a {label} ({text!r}): nodes of a safety controller and motion set points are never read or written"
        for pat in extra:
            if pat.search(text):
                return f"the site's deny list names it ({pat.pattern!r} matches {text!r})"
    return None


def namespace_deny_reason(uri: Optional[str], extra: Sequence["re.Pattern[str]"] = ()) -> Optional[str]:
    if not uri:
        return None
    if _SAFETY_NAMESPACE.search(uri):
        return f"its namespace {uri!r} is a safety namespace"
    for pat in extra:
        if pat.search(uri):
            return f"the site's deny list names its namespace ({pat.pattern!r} matches {uri!r})"
    return None


def type_deny_reason(browse_name: Optional[str], namespace_uri: Optional[str],
                     extra: Sequence["re.Pattern[str]"] = ()) -> Optional[str]:
    """A node whose type belongs to OPC UA Safety (by the type's namespace or its name)."""
    why = namespace_deny_reason(namespace_uri, extra)
    if why:
        return f"its type's {why}"
    if browse_name and _SAFETY_TYPE.search(browse_name):
        return f"its type {browse_name!r} is a type of OPC UA Safety"
    if browse_name:
        why = deny_reason(browse_name, extra=extra)
        if why:
            return f"its type: {why}"
    return None


def compile_site_deny(patterns: Optional[Iterable[Any]]) -> Tuple[List["re.Pattern[str]"], List[str]]:
    """The site's own deny list: regular expressions (case-insensitive, searched anywhere), and what is wrong with them."""
    out: List["re.Pattern[str]"] = []
    problems: List[str] = []
    for i, p in enumerate(patterns or []):
        if not isinstance(p, str) or not p.strip():
            problems.append(f"deny[{i}]: a regular expression, as text")
            continue
        try:
            out.append(re.compile(p, re.IGNORECASE))
        except re.error as e:
            problems.append(f"deny[{i}]: {p!r} is not a regular expression ({e})")
    return out, problems


# ── what the spec check says about a config ───────────────────────────────────

def security_problems(security: Any) -> List[str]:
    """What is wrong with a `security` section (policy, mode, certificates, key), each naming its field."""
    out: List[str] = []
    if not isinstance(security, Mapping):
        return ["security: this section is required: the connection is signed and encrypted, with a client certificate, and "
                "the server's certificate pinned"]
    policy = security.get("policy")
    if policy in REFUSED_POLICIES:
        out.append(f"security.policy: {policy!r} is refused: {REFUSED_POLICIES[policy]}; use one of {', '.join(POLICIES)}")
    elif policy not in POLICIES:
        out.append(f"security.policy: one of {', '.join(POLICIES)} (not {policy!r}): no other policy is taken, and there is "
                   "no setting that allows one")
    mode = security.get("mode", MODE)
    if mode != MODE:
        out.append(f"security.mode: {mode!r} is refused: the connection is {MODE}, the only mode the proxy opens")
    for field in ("certificate_file", "private_key"):
        if not security.get(field):
            out.append(f"security.{field}: required: the proxy proves itself to the machine with a client certificate and its key")
    pins = security.get("server_certificates")
    if not isinstance(pins, list) or not pins:
        out.append("security.server_certificates: required: the file (or the named list of files) the server's certificate is "
                   "accepted under; a server is never trusted on first sight")
    key = security.get("private_key")
    if isinstance(key, str) and key.strip().startswith("env:"):
        out.append("security.private_key: a key is not read from the environment: it is a handle that signs and decrypts, "
                   "so name a file reference (file:/path) or a key provider's reference, never text")
    return out


def user_problems(user: Any) -> List[str]:
    """The session's user: a user name and password, or the client certificate. Never anonymous."""
    if not isinstance(user, Mapping) or not user:
        return ["user: required: an anonymous session is refused; name a user name and password, or certificate: true "
                "(the client certificate is the user)"]
    out: List[str] = []
    has_name = bool(user.get("username"))
    cert = user.get("certificate")
    if cert not in (None, True, False):
        out.append("user.certificate: true or false")
    if has_name and cert is True:
        out.append("user: name a user name and password, or certificate: true, not both")
    if not has_name and cert is not True:
        out.append("user: an anonymous session is refused; name a user name and password, or certificate: true")
    if has_name and not user.get("password"):
        out.append("user.password: required with username (a reference: env:NAME or file:/path)")
    if user.get("password") and not has_name:
        out.append("user.username: required with password")
    return out


def node_problems(nodes: Any, extra: Sequence["re.Pattern[str]"] = ()) -> List[str]:
    """Each named node: a node id that parses, a name of its own, and not on the deny list."""
    out: List[str] = []
    seen_names: Dict[str, int] = {}
    seen_nodes: Dict[str, int] = {}
    if not isinstance(nodes, list) or not nodes:
        return ["nodes: the nodes the recipe reads, at least one: this list is the first gate, a node it does not name is "
                "never read"]
    for i, item in enumerate(nodes):
        if not isinstance(item, Mapping):
            out.append(f"nodes[{i}]: a mapping with a name and a node")
            continue
        name, node = item.get("name"), item.get("node")
        try:
            ref = parse_node(node)
        except ValueError as e:
            out.append(f"nodes[{i}].node: {e}")
            continue
        if not isinstance(name, str) or not re.match(r"^[a-z][a-z0-9_]{0,62}$", name):
            out.append(f"nodes[{i}].name: lowercase letters, digits and _ (a name of its own, as the mapping reads it)")
            continue
        if name in seen_names:
            out.append(f"nodes[{i}].name: {name!r} names nodes[{seen_names[name]}] too")
        seen_names[name] = i
        if ref.text in seen_nodes:
            out.append(f"nodes[{i}].node: {ref.text!r} is named by nodes[{seen_nodes[ref.text]}] already")
        seen_nodes[ref.text] = i
        why = deny_reason(ref.text, name, extra=extra) or namespace_deny_reason(ref.ns_uri, extra)
        if why:
            out.append(f"nodes[{i}] ({name}): refused: {why}")
        db = item.get("deadband")
        if db is not None and (not isinstance(db, Mapping) or db.get("type") not in ("absolute", "percent")
                               or not isinstance(db.get("value"), (int, float)) or isinstance(db.get("value"), bool)
                               or db.get("value") < 0):
            out.append(f"nodes[{i}].deadband: {{type: absolute|percent, value: a number from 0}}")
    return out


def write_target_problems(target: Any, where: str, extra: Sequence["re.Pattern[str]"] = ()) -> List[str]:
    """The one node (or method) a park request writes or calls: it parses, and it is not on the deny list."""
    out: List[str] = []
    if not isinstance(target, Mapping):
        return [f"{where}: a mapping"]
    for field in ("node", "object", "method"):
        if field not in target:
            continue
        try:
            ref = parse_node(target[field])
        except ValueError as e:
            out.append(f"{where}.{field}: {e}")
            continue
        why = deny_reason(ref.text, extra=extra) or namespace_deny_reason(ref.ns_uri, extra)
        if not why and field in ("node", "method"):
            why = write_name_reason(ref.ident)
        if why:
            out.append(f"{where}.{field}: refused: {why}")
    return out
