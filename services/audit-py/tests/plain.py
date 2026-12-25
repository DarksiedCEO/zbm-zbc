"""A stand-in world as JSON, from one test process to another."""

from __future__ import annotations


def tagged(v):
    """JSON has no bytes, sets, tuples or tuple keys: each container becomes [its name, its items]."""
    if isinstance(v, bytes):
        return ["bytes", v.hex()]
    if isinstance(v, dict):
        return ["dict", [[tagged(k), tagged(x)] for k, x in v.items()]]
    if isinstance(v, (list, tuple, set)):
        return [type(v).__name__, [tagged(x) for x in v]]
    return v


def plain(v):
    if not isinstance(v, list):
        return v
    name, items = v
    if name == "bytes":
        return bytes.fromhex(items)
    if name == "dict":
        return {plain(k): plain(x) for k, x in items}
    return {"list": list, "tuple": tuple, "set": set}[name](plain(x) for x in items)
