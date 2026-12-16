"""Small portable primitives. The case adapter only needs the standard library."""

import hashlib
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

VERSION = "1.0.0"


def unique(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise ValueError("duplicate JSON key: " + k)
        d[k] = v
    return d


def invalid(x):
    raise ValueError(f"non-finite JSON number {x}")


def read(path):
    return json.loads(
        Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=unique, parse_constant=invalid
    )


def encode(obj):
    return (
        json.dumps(
            obj,
            ensure_ascii=False,
            allow_nan=False,
            indent=2,
            default=lambda v: v.item() if hasattr(v, "item") else invalid(type(v)),
        )
        + "\n"
    )


def write(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("." + path.name + ".part")
    tmp.write_text(obj if isinstance(obj, str) else encode(obj), encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for data in iter(lambda: f.read(65536), b""):
            h.update(data)
    return h.hexdigest()


def pointer(obj, ref):
    if ref == "":
        return obj
    if not ref.startswith("/"):
        raise ValueError(f"JSON Pointer expected: {ref}")
    for token in ref.split("/")[1:]:
        key = token.replace("~1", "/").replace("~0", "~")
        obj = obj[int(key)] if isinstance(obj, list) else obj[key]
    return obj


def quote(name):
    return '"' + name.replace('"', '""') + '"'


@contextmanager
def database(path):
    db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=3)
    try:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        end = time.monotonic() + 30
        db.set_progress_handler(lambda: int(time.monotonic() > end), 10000)
        yield db
    finally:
        db.close()


def schema(db):
    return {
        t: {
            "kind": k,
            "fields": [list(x) for x in db.execute("PRAGMA table_info(" + quote(t) + ")")],
            "foreign_keys": [
                list(x) for x in db.execute("PRAGMA foreign_key_list(" + quote(t) + ")")
            ],
        }
        for t, k in db.execute(
            "SELECT name,type FROM sqlite_master WHERE "
            "type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    }


def restrict(db):
    # Apply after trusted introspection. Disallow attach, mutable operations and PRAGMAs.
    safe = {
        sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_READ,
        sqlite3.SQLITE_FUNCTION,
        getattr(sqlite3, "SQLITE_RECURSIVE", 33),
    }

    def authorize(action, a, b, *_):
        if action not in safe or (
            action == sqlite3.SQLITE_FUNCTION
            and (b or "").lower() in {"load_extension", "readfile", "writefile"}
        ):
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    db.set_authorizer(authorize)
