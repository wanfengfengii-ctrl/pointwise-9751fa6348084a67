import argparse
import json
from contextlib import closing
from http.client import HTTPConnection
from urllib.parse import urlencode

from bench.http import dispatch_workshop_request
from workshop_db import SCHEMA, connect, pack


def seed(post, flipped):
    names = "abcduv"
    board = "返工样板·夹向未定" if flipped else "返工样板·两列互换"
    old_cells = [
        {"name": name, "row": i % 2, "column": (i // 2) * 3, "tile": "青", "marker": "mark-" + name}
        for i, name in enumerate(names)
    ]
    new_cells = [dict(cell, name="n" + cell["name"], marker=None) for cell in old_cells]
    old = post("/publish", {"board": board, "cells": pack(old_cells)})
    new = post("/publish", {"board": board, "cells": pack(new_cells)})
    cases = [("straight", names), ("swap", "cdabuv")]
    if flipped:
        cases.append(("swap-reversed", "dcabuv"))
    candidates = [
        {"name": label, "mapping": {source: "n" + target for source, target in zip(names, order)}}
        for label, order in cases
    ]
    review = post("/remount", {"source": old["id"], "target": new["id"], "candidates": pack(candidates)})
    seams = {}
    for prefix, edition in (("old", old), ("new", new)):
        slots = {0: "left", 3: "right", 6: "fixed"}
        for seam in edition["seams"]:
            column = seam["endpoints"][0][1]
            seams[prefix + "_" + slots[column]] = seam["id"]
    return {"board": board, "fit": review["fit"]["id"], "source": old["id"], "target": new["id"],
            "seams": seams, "compatible": [item["name"] for item in review["compatible"]]}


def check_created(path, status, body):
    if status != 201:
        raise RuntimeError(f"{path} returned {status}: {body.decode()}")
    return json.loads(body)


def main():
    parser = argparse.ArgumentParser(description="准备返工演练用的固定版与改框候选")
    parser.add_argument("--port", type=int, help="将样板发布到正在运行的工坊")
    args = parser.parse_args()
    if args.port is None:
        with closing(connect(":memory:")) as db:
            db.executescript(SCHEMA)

            def post(path, fields):
                body = urlencode(fields).encode()
                result = dispatch_workshop_request(db, "POST", path, body, wants_json=True)
                return check_created(path, result.status, result.body)

            examples = [seed(post, flipped) for flipped in (False, True)]
    else:
        with closing(HTTPConnection("127.0.0.1", args.port, timeout=5)) as client:
            def post(path, fields):
                client.request("POST", path, urlencode(fields).encode(), {
                    "Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded",
                })
                result = client.getresponse()
                return check_created(path, result.status, result.read())

            examples = [seed(post, flipped) for flipped in (False, True)]
    print(json.dumps(examples, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
