"""Post-erasure checkpoint rollback. Identical injections and digest for every decoder."""

import argparse
import json
import zlib
from collections import Counter
from hashlib import sha256
from pathlib import Path
from struct import Struct

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from erasemap.adam_repair import WORDS, decode, encode, issue, powers, recover, restore
from erasemap.adam_rollback import MAIN, inject
from erasemap.adam_study import BATCH, SEEDS, SHARDS, Adam, AdamStudy, _fit
from erasemap.neural_state import SIZE, gradient

ROOT = Path(__file__).resolve().parents[1] / "benchmark"
PLAN = "cfec9005dd1a3c720344e8220ca04c0e012791c1cfe0f88b9dbf59c6278cb6d5"
ALIGN = "f23294d0ef33f655d6475440ae01c75756719ffa6a8db582c76cc89a5eda6cca"
NAMES = (*MAIN, *(f"offset{i}" for i in range(4)))
PARTS = Struct(">Q")
METHODS = ("hash", "sparse", "window", "paired", "xor", "xor_crc", "union", "duplicate")


def parity(data):
    sums = [0] * 4
    for i, (v,) in enumerate(PARTS.iter_unpack(data)):
        sums[i % 4] ^= v
    return sums


def stripe_search(raw, expected, reference, crc):
    """One stripe correction per nonzero residue. CRC prefilter uses four extra bytes."""
    errors = {
        j: a ^ b for j, (a, b) in enumerate(zip(parity(raw), expected, strict=True)) if a != b
    }
    stripes = sorted(errors)
    if not stripes:
        return None, 0, 0

    def supports():
        for i in range(WORDS - 3):
            yield [i + (s - i) % 4 for s in stripes]
        for i in range(SIZE, 2 * SIZE - 1):
            loc = {k % 4: k for k in (i, i + 1, i + SIZE, i + SIZE + 1)}
            yield [loc[s] for s in stripes]
        if len(stripes) == 2:
            for i in range(stripes[0], WORDS, 4):
                for j in range(stripes[1], WORDS, 4):
                    yield [i, j]

    work = prefilter = 0
    buf = bytearray(raw)
    for indices in supports():
        for i in indices:
            PARTS.pack_into(buf, 8 * i, PARTS.unpack_from(raw, 8 * i)[0] ^ errors[i % 4])
        work += 1
        if zlib.crc32(buf) == crc:
            prefilter += 1
        if sha256(buf).digest() == reference:
            return bytes(buf), work, prefilter
        for i in indices:
            buf[8 * i : 8 * i + 8] = raw[8 * i : 8 * i + 8]
    return None, work, prefilter


def trial(study, owner, key):
    pos, shard = divmod(study.data.owners.index(owner), SHARDS)
    route = study.data.owners[shard::SHARDS]
    kept = route[:pos] + route[pos + 1 :]
    state = _fit(study.data, Adam.initial(study.seed, shard), kept)
    raw, old = encode(state), encode(study.original[shard])
    context = study.context(shard, kept).encode()
    record = issue(state, context, key)
    pin = sha256(record).digest()
    batch = study.data.parts[kept[0], 1][:BATCH]
    after = state.advance(gradient(state.weights, batch))
    digest, sums, stripes, crc = sha256(raw).digest(), powers(raw), parity(raw), zlib.crc32(raw)
    for name in NAMES:
        image = inject(raw, old, owner, study.seed, name)
        damaged = decode(image)
        changed = sum(image[i : i + 8] != raw[i : i + 8] for i in range(0, len(raw), 8))
        before = damaged.advance(gradient(damaged.weights, batch))
        counters = Counter(
            n=1,
            touched=int(changed > 0),
            words=changed,
            same_weights=int(state.weights == damaged.weights),
            same_next=int(after.weights == before.weights),
        )
        results = {}
        if image == raw:
            results = {m: (image, 0) for m in METHODS}
        else:
            results.update(hash=(None, 0), duplicate=(raw, 1))
            candidate, checks, filtered = stripe_search(image, stripes, digest, crc)
            results.update(xor=(candidate, checks), xor_crc=(candidate, filtered))
            for mode in ("sparse", "window", "paired"):
                r = recover(image, digest, sums, mode)
                results[mode] = (encode(r.state) if r.state else None, r.attempts)
        r = restore(image, context, record, pin, key.public_key())
        results["union"] = (encode(r.state) if r.state else None, r.attempts)
        # All policies with the same recovered bytes have the same continuation.
        for recovered in {v for v, _ in results.values() if v is not None}:
            clean = decode(recovered)
            nxt = clean.advance(gradient(clean.weights, batch))
            if raw != recovered or encode(nxt) != encode(after):
                raise AssertionError("Wrong acceptance or continuation")
        for method, (candidate, work) in results.items():
            counters[method] = int(bool(changed) and candidate is not None)
            counters[method + "_hashes"] = work
            counters[method + "_declined"] = int(candidate is None)
        yield name, counters


def run():
    for name, h in (("adam-repair-v1", PLAN), ("adam-repair-stripes-v1", ALIGN)):
        if sha256((ROOT / (name + ".txt")).read_bytes()).hexdigest() != h:
            raise ValueError("Plan mismatch")
    key = Ed25519PrivateKey.generate()
    body = {}
    for corpus in ("har", "emg"):
        rows = {name: Counter() for name in NAMES}
        by_seed = {}
        for seed in SEEDS:
            study = AdamStudy(corpus, seed)
            ids = sha256()
            for owner in study.data.owners:
                for name, row in trial(study, owner, key):
                    rows[name].update(row)
                    ids.update(json.dumps([owner, name, row], sort_keys=True).encode())
            by_seed[str(seed)] = ids.hexdigest()
            print(corpus, seed, flush=True)
        total = Counter()
        for name in MAIN[1:6]:
            total.update(rows[name])
        primary = total["union"] == total["touched"] and all(
            total["union"] > total[m] for m in ("sparse", "window", "paired", "xor")
        )
        body[corpus] = dict(rows=rows, primary=primary, inside=total, seed_digest=by_seed)
        print("primary", primary, {k: total[k] for k in METHODS}, flush=True)
    return dict(
        schema="erasemap.adam.repair-study.v1",
        protocol=PLAN,
        alignment=ALIGN,
        results=body,
        primary=all(v["primary"] for v in body.values()),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    g = parser.add_mutually_exclusive_group(required=True)
    g.add_argument("--output", type=Path)
    g.add_argument("--check", type=Path)
    args = parser.parse_args()
    blob = json.dumps(run(), indent=2, sort_keys=True) + "\n"
    if args.output:
        with args.output.open("x", encoding="utf-8") as f:
            f.write(blob)
    elif args.check.read_text(encoding="utf-8") != blob:
        raise ValueError("Changed benchmark results")
    else:
        print("Verified all cases and work counts")
