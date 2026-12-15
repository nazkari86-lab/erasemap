"""Loopback PyTorch fixture with isolated same-version rollbacks. No checkpoint uploads."""

import argparse
import json
import tempfile
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Event, Thread
from urllib.request import Request, urlopen

import torch
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from erasemap.live_stores import _load_unique
from erasemap.model_seal import evaluate, observation, snapshot
from erasemap.proof_bundle import commitment
from erasemap.step_record import record_updates

ARCH = "torch.Linear(2,2) with bias / float64 / argmax / v1"
COPY = "refit-v1"
INPUTS = [[0.0, 1.0], [1.0, 0.0]]
TARGETS = {"copy": [], "stale": ["optimizer"], "weights": ["model"], "settings": ["layout"]}


def fit(directory, steps):
    trainer = Ed25519PrivateKey.generate()
    monitor = Ed25519PrivateKey.generate()

    def create():
        model = torch.nn.Linear(2, 2, dtype=torch.float64)
        return model, torch.optim.Adam(model.parameters(), lr=0.01, foreach=False)

    torch.manual_seed(152)
    model, optimizer = create()
    x = torch.tensor(INPUTS, dtype=torch.float64)
    y = torch.tensor([1, 0])
    with record_updates(optimizer, trainer, model=model, architecture=ARCH) as event:
        for _ in range(steps):
            optimizer.zero_grad()
            torch.nn.functional.cross_entropy(model(x), y).backward()
            optimizer.step()
    if any(slot["step"].item() != steps for slot in optimizer.state.values()):
        raise ValueError("Unexpected Adam counter")
    record = event.seal_state(COPY, monitor.public_key())
    (directory / "checkpoint.esm").write_bytes(record)
    (directory / "pin.txt").write_text(event.pin, encoding="utf-8")
    (directory / "inputs.csv").write_text("0,1\n1,0\n", encoding="utf-8")
    from copy import deepcopy

    slots = {}
    for name in (*TARGETS, "live"):
        other, opt = create()
        other.load_state_dict(deepcopy(model.state_dict()))
        opt.load_state_dict(deepcopy(optimizer.state_dict()))
        if name == "stale":
            next(iter(opt.state.values()))["exp_avg"].zero_()
        if name in ("weights", "live"):
            with torch.no_grad():
                other.bias[0].add_(0.001 if name == "weights" else 0.1)
        if name == "settings":
            opt.param_groups[0]["lr"] = 0.03
        slots["/" + name] = (other.eval(), opt)
    return slots, monitor, json.loads(record), event.pin


@contextmanager
def service(directory, steps):
    slots, key, record, pin = fit(directory, steps)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            n = int(self.headers.get("Content-Length", "0"))
            if self.path not in slots or not 1 <= n <= 16384:
                self.send_error(400)
                return
            try:
                obj = json.loads(self.rfile.read(n), object_pairs_hook=_load_unique)
                xs = obj["inputs"]
                if not 1 <= len(xs) <= 16 or any(len(x) != 2 for x in xs):
                    raise ValueError
                model, opt = slots[self.path]
                with torch.no_grad():
                    predictions = model(torch.tensor(xs, dtype=torch.float64)).argmax(1).tolist()
                version = "current" if self.path == "/live" else COPY
                if "audit_challenge" in obj:
                    reply = observation(
                        key,
                        version,
                        obj["audit_challenge"],
                        xs,
                        predictions,
                        snapshot(model, opt, ARCH),
                    )
                else:
                    reply = dict(model_version=version, predictions=predictions)
                data = json.dumps(reply, allow_nan=False).encode()
            except (ValueError, KeyError, RuntimeError, OverflowError, TypeError, RecursionError):
                self.send_error(400)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", record, pin
        finally:
            server.shutdown()
            thread.join()


def self_test():
    from secrets import token_hex

    for steps in (1, 2, 3, 127):
        with (
            tempfile.TemporaryDirectory() as folder,
            service(Path(folder), steps) as (url, ref, pin),
        ):
            expected = None
            for route, changed in TARGETS.items():
                nonce = token_hex(32)
                body = json.dumps(dict(inputs=INPUTS, audit_challenge=nonce)).encode()
                with urlopen(Request(url + "/" + route, data=body), timeout=5) as response:
                    obj = json.load(response)
                report = evaluate(ref, obj, pin, nonce, commitment(INPUTS), len(INPUTS))
                if report["changed"] != changed or ref["steps"] != steps:
                    raise ValueError("Missed rollback")
                if route == "copy":
                    expected = obj["predictions"]
                if route == "stale" and obj["predictions"] != expected:
                    raise ValueError("Unmatched inputs")
                try:
                    evaluate(ref, obj, pin, token_hex(32), commitment(INPUTS), len(INPUTS))
                except ValueError:
                    pass
                else:
                    raise AssertionError("Accepted a stale challenge")
                print(steps, route, report["status"], changed, "replay refused")


def main():
    parser = argparse.ArgumentParser()
    g = parser.add_mutually_exclusive_group(required=True)
    g.add_argument("--self-test", action="store_true")
    g.add_argument("--output", type=Path, help="new directory for the local fixture")
    parser.add_argument("--steps", type=int, default=2)
    args = parser.parse_args()
    torch.set_num_threads(1)
    if args.self_test:
        self_test()
        return
    if not 1 <= args.steps <= 10000:
        parser.error("Choose 1 to 10000 steps for this example.")
    args.output.mkdir(mode=0o700)
    with service(args.output, args.steps) as (url, _, pin):
        print("Код запуска", pin)
        print("Рабочая модель", url + "/live")
        print("Копии", *(url + "/" + name for name in TARGETS), flush=True)
        try:
            Event().wait()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
