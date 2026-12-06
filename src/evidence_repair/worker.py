"""This file is executed inside the container. It never receives answer keys."""

import json
import os
import socket
import sys
from pathlib import Path

from typing import Any


def pack(value: Any):
    """Constrain output to plain data. The controller never unpickles worker data."""
    kind = type(value)
    if kind in (type(None), bool, int, float, str):
        return value
    if kind in (list, tuple, set, frozenset):
        return {"kind": kind.__name__, "items": [pack(item) for item in value]}
    if kind is dict:
        return {"kind": "dict", "items": [[pack(k), pack(v)] for k, v in value.items()]}
    raise TypeError("unsupported result type")


def main():
    job = json.load(sys.stdin)
    if job.get("probe"):
        # Linux can create inactive tunnel devices even in an isolated namespace.
        active = [name for _, name in socket.if_nameindex()
                  if int(Path("/sys/class/net", name, "flags").read_text(), 16) & 1]
        print(json.dumps({
            "uid": os.getuid(),
            "active_interfaces": sorted(active),
            "python": '.'.join(map(str, sys.version_info[:3])),
            "no_new_privileges": "NoNewPrivs:\t1" in Path("/proc/self/status").read_text(),
        }))
        return
    # Save the protocol descriptor and discard candidate stdout and stderr.
    protocol = os.fdopen(os.dup(1), "w", buffering=1)
    with open(os.devnull, "r+b") as null:
        for fd in (0, 1, 2):
            os.dup2(null.fileno(), fd)
    code = job["code"]
    try:
        namespace = {"__name__": "candidate"}
        exec(compile(code, "<candidate>", "exec"), namespace)
        function = namespace.get(job["entry"])
        if not callable(function):
            raise LookupError
    except BaseException:
        protocol.write(json.dumps({"init_error": True}) + "\n")
        return
    for args in job["args"]:
        try:
            record = json.dumps({"value": pack(function(*args))}, allow_nan=False)
            if len(record) > 65536:
                raise ValueError("oversized result")
        except BaseException:
            record = '{"error":true}'
        protocol.write(record + "\n")


if __name__ == "__main__":
    main()
