import json
import subprocess
import sys
from dataclasses import replace
from itertools import product

import pytest

from erasemap.cohort_head import fit
from erasemap.pair_data import custom, public
from erasemap.proof_bundle import canonical_json
from erasemap.reader_packet import parse, pin, read_packet, request
from erasemap.reader_panel import prepare, receive
from erasemap.reader_plan import check, frontier
from scripts.verify_reader_frontier import frontier as reference

INPUT = dict(dataset="mhealth", csv="", drop="5", blocked="", lost="", cap="1", protect="1")


def test_oracle_against_paths():
    for n in range(3, 7):
        order = tuple(reversed(range(n)))
        counts = tuple(i % 3 + 1 for i in order)
        for flags in product(range(3), repeat=n - 1):
            drop = (0, *(i + 1 for i, x in enumerate(flags) if x == 1))
            blocked = tuple(i + 1 for i, x in enumerate(flags) if x == 2)
            if len(drop) == n:
                continue
            for lost in ((), (1,), (0, 2)):
                args = order, counts, drop, lost, blocked
                points = frontier(*args)
                assert tuple(c.point for c in points) == reference(*args)
                for c in points:
                    check(c, *args, False, n)
                private = frontier(*args, protect=True)
                assert bool(private) == bool(frontier(*args, matching=True))
                for c in private:
                    check(c, *args, True, n)
                    assert set(c.exposed).isdisjoint(blocked)
    with pytest.raises(ValueError):
        frontier((0, 1, 2), (1, 2, 3), ())


def test_budget_and_consent(monkeypatch):
    data = public("mhealth")
    small = prepare(INPUT)
    fast = prepare(dict(INPUT, cap="8"))
    assert small["plan"]["exposed"] == [1] and small["plan"]["read"] == 343
    assert fast["plan"]["exposed"] == [2, 6, 3] and fast["plan"]["read"] == 315
    keep = tuple(r for i, rows in enumerate(data.train) if i != 4 for r in rows)
    for record in (small, fast):
        raw = record["packet"].encode()
        result = read_packet(raw, record["digest"])
        assert result["state"] == data.block(keep).digest
        assert result["model"]["weights"] == fit(data.block(keep)).weights
        assert result["state"].encode() not in raw
    case = dict(INPUT, drop="1,3", blocked="5,8", cap="4")
    loose = prepare(dict(case, protect="0"))
    assert not loose["matching"] and set(loose["plan"]["exposed"]) == {4, 5, 6, 8}

    def denied(*_):
        raise AssertionError("Publisher should never be called")

    monkeypatch.setattr("erasemap.reader_panel.publish", denied)
    for args, expected in (
        (case, "BLOCKED"),
        (dict(case, lost="6"), "UNAVAILABLE"),
        (dict(INPUT, cap="0"), "LIMIT"),
    ):
        obj = prepare(args)
        assert obj["status"] == expected and "packet" not in obj
    for invalid in (
        dict(drop=""),
        dict(cap="01"),
        dict(drop="5,5"),
        dict(blocked="5"),
        dict(lost="9"),
        dict(dataset="csv"),
        dict(protect="true"),
    ):
        with pytest.raises(ValueError):
            prepare(dict(INPUT, **invalid))


def test_clean_room_custom(tmp_path):
    text = "owner,class,x1,x2\n" + "".join(
        f"{i},{1 + j % 2},{-901 + i * j},{j * 61}\n" for i in range(1, 11) for j in range(7)
    )
    data = custom(text)
    p = prepare(dict(INPUT, dataset="csv", csv=text))
    keep = tuple(x for i, rows in enumerate(data.train) if i != 4 for x in rows)
    packet = tmp_path / "only.esm"
    packet.write_bytes(p["packet"].encode())
    cmd = [
        sys.executable,
        "-IB",
        "-m",
        "erasemap.reader_worker",
        p["digest"],
        "--packet",
        packet.name,
        "--output",
        "head.json",
    ]
    subprocess.run(cmd, cwd=tmp_path, check=True)
    output = tmp_path / "head.json"
    report = json.loads(output.read_bytes())
    assert report["state"] == data.block(keep).digest
    assert report == receive({k: p[k] for k in ("packet", "digest")})
    assert subprocess.run(cmd, cwd=tmp_path).returncode == 1
    assert json.loads(output.read_bytes()) == report
    with pytest.raises(ValueError):
        receive(dict(packet=p["packet"], digest="0" * 64))


def test_forgeries():
    p = prepare(INPUT)
    raw = p["packet"].encode()
    q, c, pieces = parse(raw, pin(raw))
    for obj in (
        replace(c, files=c.files + c.files),
        replace(c, exposed=()),
        replace(c, cost=1),
        replace(c, raw=((4, 1),)),
        replace(c, files=(8,)),
        replace(c, files=(4,)),
        replace(c, raw=()),
    ):
        with pytest.raises(ValueError):
            q.validate(obj)
    assert request(public("mhealth"), q.drop, (), (), True, 1) == q
    for key, value in (
        ("order", []),
        ("drop", [True]),
        ("cap", True),
        ("cap", 0),
        ("protect", 0),
        ("lost", [7, 7]),
        ("counts", [0] * 8),
        ("classes", 42),
        ("ids", None),
    ):
        b = json.loads(raw)
        b["request"][key] = value
        x = canonical_json(b)
        with pytest.raises(ValueError):
            read_packet(x, pin(x))
    a = next(iter(pieces))
    for extra in (
        {},
        dict(pieces, evil=""),
        dict(pieces, **{a: "???"}),
        dict(pieces, **{a: "A" * len(pieces[a])}),
    ):
        b = json.loads(raw)
        b["payload"] = extra
        x = canonical_json(b)
        with pytest.raises(ValueError):
            read_packet(x, pin(x))
    for b in (raw + b" ", raw[:12], b"{}", b"\xff", raw.replace(b'"cap":1', b'"cap":1,"cap":1')):
        with pytest.raises(ValueError):
            read_packet(b, pin(b))
