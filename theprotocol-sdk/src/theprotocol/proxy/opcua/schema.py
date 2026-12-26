"""The parts of the OPC UA source's and sink's config that are the same for both: the connection."""
from __future__ import annotations

from typing import Any, Dict, List, Mapping

from . import guard

SECURITY_SCHEMA: Dict[str, Any] = {
    "type": "object", "additionalProperties": False,
    "required": ["policy", "certificate_file", "private_key", "server_certificates"],
    "description": "The connection is signed and encrypted: a policy from the short list, our client certificate and key, and "
                   "the server's certificate pinned. Nothing here can be set to accept less.",
    "properties": {
        # the policy and mode are checked by check_config (one message with the reason), not by an enum here
        "policy": {"type": "string", "description": "Basic256Sha256, Aes128_Sha256_RsaOaep or Aes256_Sha256_RsaPss."},
        "mode": {"type": "string", "description": "SignAndEncrypt: the only mode, and the default."},
        "certificate_file": {"type": "string", "minLength": 1,
                             "description": "Our client certificate (PEM or DER); its application URI is the connection's."},
        "private_key": {"type": "string", "x-secret": True,
                        "description": "Our key, as a reference (file:/path, or a key provider's): taken as something that signs "
                                       "and decrypts, never as text. Not env:."},
        "key_password": {"type": "string", "x-secret": True, "description": "The key file's password, when it is encrypted."},
        "server_certificates": {"type": "array", "minItems": 1, "maxItems": 16,
                                "items": {"type": "string", "minLength": 1},
                                "description": "The server's certificate, as the file it is pinned by (or the named list of files, "
                                               "for a certificate that is being replaced)."},
    },
}

USER_SCHEMA: Dict[str, Any] = {
    "type": "object", "additionalProperties": False,
    "description": "Who the session is: a user name and password, or certificate: true (the client certificate). An anonymous "
                   "session is refused.",
    "properties": {
        "username": {"type": "string", "minLength": 1},
        "password": {"type": "string", "x-secret": True},
        "certificate": {"type": "boolean"},
    },
}

DENY_SCHEMA: Dict[str, Any] = {
    "type": "array", "items": {"type": "string", "minLength": 1}, "maxItems": 200,
    "description": "The site's own additions to the deny list: regular expressions (case-insensitive) searched in a node's id, "
                   "name, browse name, type and parents. The built-in list (safety controllers, motion set points) stays "
                   "whatever this says.",
}


def connection_properties() -> Dict[str, Any]:
    return {
        "endpoint": {"type": "string", "pattern": r"^opc\.tcp://[^/\s]+", "description": "opc.tcp://host:port[/path]"},
        "application_uri": {"type": "string", "minLength": 1,
                            "description": "Our application URI; it must be in the client certificate (default: its first one)."},
        "security": SECURITY_SCHEMA,
        "user": USER_SCHEMA,
        "timeout_s": {"type": "number", "exclusiveMinimum": 0, "maximum": 120, "default": 10},
        "deny": DENY_SCHEMA,
    }


def connection_problems(cfg: Mapping[str, Any]) -> List[str]:
    """What check_config says about the connection part, for the source and the sink alike."""
    out: List[str] = []
    out.extend(guard.security_problems(cfg.get("security")))
    out.extend(guard.user_problems(cfg.get("user")))
    return out
