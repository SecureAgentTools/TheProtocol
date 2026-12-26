"""V0688 ANP-KEY: which Ed25519 public keys this registry accepts.

A key is taken only when its 32 bytes are the canonical encoding of a point on the curve and that point is not one of small order (a point whose
multiple by 8 is the identity). Such a key verifies a signature that was made without any secret, and an encoding of the same point written another
way (a y coordinate at or above p, or a sign bit on x = 0) is a second spelling of the same key. The library's own verification accepts them, so the
check is made here, on the bytes, before a key is used or kept.
"""
from __future__ import annotations

from typing import Optional, Tuple

_P = 2 ** 255 - 19
_D = (-121665 * pow(121666, _P - 2, _P)) % _P
_SQRT_M1 = pow(2, (_P - 1) // 4, _P)

Point = Tuple[int, int]


def _decode(raw: bytes) -> Optional[Point]:
    """The affine point of a canonical encoding that lies on the curve, else None."""
    if not isinstance(raw, (bytes, bytearray)) or len(raw) != 32:
        return None
    value = int.from_bytes(raw, "little")
    sign, y = value >> 255, value & ((1 << 255) - 1)
    if y >= _P:
        return None
    u, v = (y * y - 1) % _P, (_D * y * y + 1) % _P
    x = (u * pow(v, 3, _P) * pow(u * pow(v, 7, _P), (_P - 5) // 8, _P)) % _P
    if (v * x * x - u) % _P:
        x = (x * _SQRT_M1) % _P
        if (v * x * x - u) % _P:
            return None
    if x == 0 and sign == 1:
        return None
    if (x & 1) != sign:
        x = _P - x
    return x, y


def _add(a: Point, b: Point) -> Point:
    (x1, y1), (x2, y2) = a, b
    t = (_D * x1 * x2 * y1 * y2) % _P
    return (((x1 * y2 + x2 * y1) * pow(1 + t, _P - 2, _P)) % _P, ((y1 * y2 + x1 * x2) * pow(1 - t, _P - 2, _P)) % _P)


def public_key_accepted(raw: object) -> bool:
    """True when the 32 bytes are a canonical encoding of a point of the curve that is not of small order."""
    point = _decode(raw) if isinstance(raw, (bytes, bytearray)) else None
    if point is None:
        return False
    for _ in range(3):
        point = _add(point, point)
    return point != (0, 1)
