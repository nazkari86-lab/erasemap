"""Signed checkpoint and fresh deployment observation. The monitor is a trust boundary."""

from __future__ import annotations

import json
import math
import re
from hashlib import sha256
from secrets import token_hex
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from erasemap.live_external_audit import ModelTarget, _service_json
from erasemap.live_stores import StoreError, _load_unique
from erasemap.proof_bundle import canonical_json, commitment
from erasemap.step_record import _version, parse_pin

RECORD = "erasemap.completed-steps.v2"
OBSERVATION = "erasemap.deployed-state.v1"
REPORT = "erasemap.state-check.v1"
FIELDS = ("revision", "pin", "record", "inputs")
PARTS = ("model", "optimizer", "layout")
HEX = re.compile("[0-9a-f]{64}")


def parse_inputs(raw: str) -> tuple[tuple[float, ...], ...]:
    lines = [line for line in raw.splitlines() if line.strip()]
    if not 1 <= len(lines) <= 16:
        raise ValueError("Expected 1-16 vectors")
    result = []
    for line in lines:
        columns = line.split(",")
        if not 1 <= len(columns) <= 256 or any(not c.strip() or "_" in c for c in columns):
            raise ValueError("Invalid dimension")
        x = tuple(float(val) for val in columns)
        if not all(math.isfinite(v) and abs(v) <= 1e12 for v in x):
            raise ValueError("Invalid feature")
        result.append(x)
    if len({len(v) for v in result}) != 1 or len(set(result)) != len(lines):
        raise ValueError("Expect distinct vectors of same length")
    return tuple(result)


def _valid_hash(s: object) -> bool:
    return type(s) is str and bool(HEX.fullmatch(s))


def _tensor(tensor: Any) -> list[Any]:
    # CPU, contiguous logical order. Do not serialize storage padding or Python objects.
    import torch  # type: ignore[import-not-found]

    if (
        not isinstance(tensor, torch.Tensor)
        or tensor.layout != torch.strided
        or (tensor.is_quantized or tensor.is_complex() or tensor.device.type == "meta")
    ):
        raise ValueError("Unsupported tensor")
    x = tensor.detach().cpu().resolve_neg().contiguous()
    if x.is_floating_point() and not torch.isfinite(x).all().item():
        raise ValueError("Nonfinite state")
    data = x.reshape(-1).view(torch.uint8).numpy()
    return [str(x.dtype), list(x.shape), sha256(memoryview(data)).hexdigest()]


def snapshot(model: Any, optimizer: Any, architecture: str) -> dict[str, str]:
    """Hash a quiescent single-process torch model and optimizer. No checkpoint unpickling."""
    import sys

    if not _version(architecture) or sys.byteorder != "little":
        raise ValueError("Expected an architecture tag and little endian host")
    tensors = model.state_dict()
    names = {id(t): name for name, t in model.named_parameters()}
    if not names or any(type(k) is not str for k in tensors):
        raise ValueError("Model has no named parameters")
    weights = {name: _tensor(t) for name, t in tensors.items()}
    groups = []
    slots = {}
    seen = set()
    for group in optimizer.param_groups:
        ordered = []
        for param in group["params"]:
            name = names.get(id(param))
            if name is None or name in seen:
                raise ValueError("Ambiguous optimizer parameter")
            seen.add(name)
            ordered.append(name)
            state = optimizer.state.get(param, {})
            if not state or any(type(k) is not str for k in state):
                raise ValueError("Optimizer state missing")
            slots[name] = {k: _tensor(v) for k, v in state.items()}
        groups.append([ordered, {k: v for k, v in group.items() if k != "params"}])
    if not slots or len(optimizer.state) != len(slots):
        raise ValueError("Unexpected optimizer state")

    def digest(obj: Any) -> str:
        return sha256(canonical_json(obj)).hexdigest()

    return dict(
        model=digest(weights),
        optimizer=digest(slots),
        layout=digest(
            [
                architecture,
                type(optimizer).__module__,
                type(optimizer).__qualname__,
                groups,
                [name for name, _ in model.named_parameters()],
                sorted(n for n, p in model.named_parameters() if p.requires_grad),
            ]
        ),
    )


def _state(value: Any) -> bool:
    return (
        type(value) is dict and set(value) == set(PARTS) and all(map(_valid_hash, value.values()))
    )


def _signature(obj: dict[str, Any], key: Ed25519PublicKey) -> None:
    sig = obj["signature"]
    if type(sig) is not str or not re.fullmatch("[0-9a-f]{128}", sig):
        raise ValueError("Malformed signature")
    try:
        key.verify(
            bytes.fromhex(sig), canonical_json({k: v for k, v in obj.items() if k != "signature"})
        )
    except InvalidSignature:
        raise ValueError("Wrong signature") from None


def read_seal(obj: Any, pin: str) -> dict[str, Any]:
    key, event = parse_pin(pin)
    if (
        type(obj) is not dict
        or set(obj) != {"schema", "event", "steps", "copy", "state", "monitor", "signature"}
        or obj["schema"] != RECORD
        or obj["event"] != event
        or not _version(obj["copy"])
        or type(obj["steps"]) is not int
        or not 1 <= obj["steps"] < 2**53
        or not _state(obj["state"])
        or not _valid_hash(obj["monitor"])
    ):
        raise ValueError("Expected a signed checkpoint")
    _signature(obj, key)
    return obj


def observation(
    key: Ed25519PrivateKey,
    version: str,
    challenge: str,
    inputs: list[list[float]],
    predictions: list[int],
    state: dict[str, str],
) -> dict[str, Any]:
    """Call only inside the serving lock with freshly computed state and outputs."""
    if (
        not _valid_hash(challenge)
        or not _version(version)
        or not _state(state)
        or not 1 <= len(inputs) <= 16
        or len(inputs) != len(predictions)
        or any(type(i) is not int or not 0 <= i <= 9 for i in predictions)
        or any(not 1 <= len(row) <= 256 or not all(math.isfinite(x) for x in row) for row in inputs)
    ):
        raise ValueError("Invalid observation")
    body = dict(
        schema=OBSERVATION,
        model_version=version,
        nonce=challenge,
        input_digest=commitment(inputs),
        predictions=predictions,
        state=state,
    )
    return dict(body, signature=key.sign(canonical_json(body)).hex())


def evaluate(
    record: dict[str, Any],
    seen: dict[str, Any],
    pin: str,
    nonce: str,
    input_digest: str,
    count: int,
) -> dict[str, Any]:
    ref = read_seal(record, pin)
    if (
        type(seen) is not dict
        or set(seen)
        != {"schema", "model_version", "nonce", "input_digest", "predictions", "state", "signature"}
        or seen["schema"] != OBSERVATION
        or seen["model_version"] != ref["copy"]
        or not _valid_hash(nonce)
        or seen["nonce"] != nonce
        or type(input_digest) is not str
        or not re.fullmatch("sha256:[0-9a-f]{64}", input_digest)
        or seen["input_digest"] != input_digest
        or not _state(seen["state"])
        or type(seen["predictions"]) is not list
        or type(count) is not int
        or not 1 <= count <= 16
        or len(seen["predictions"]) != count
        or any(type(v) is not int or not 0 <= v <= 9 for v in seen["predictions"])
    ):
        raise ValueError("Inconsistent observation")
    _signature(seen, Ed25519PublicKey.from_public_bytes(bytes.fromhex(ref["monitor"])))
    changed = [k for k in PARTS if seen["state"][k] != ref["state"][k]]
    return dict(
        schema=REPORT,
        record=ref,
        observation=seen,
        changed=changed,
        status="DIFFERENT" if changed else "MATCH",
        pin_hash=commitment(pin),
    )


def inspect_copy(
    target: ModelTarget | None, version: str, fields: dict[str, str], revision: str
) -> dict[str, Any]:
    if target is None or not revision or fields["revision"] != revision:
        raise StoreError("Выберите подключённую копию и обновите настройки.")
    try:
        pin = fields["pin"]
        text = fields["record"]
        if len(text) > 4096:
            raise ValueError
        seal = read_seal(json.loads(text, object_pairs_hook=_load_unique), pin)
        if version and version != seal["copy"]:
            raise ValueError
        xs = parse_inputs(fields["inputs"])
    except (RecursionError, ValueError):
        raise StoreError(
            "Проверьте код запуска, подписанный файл состояния, версию копии и входы."
        ) from None
    nonce = token_hex(32)
    payload = {"inputs": xs, "audit_challenge": nonce}
    # Neither the expected digest, the event, the trainer key nor the file leaves the panel.
    seen = _service_json(target.endpoint, "Authorization", target.key, payload, timeout=10)
    try:
        return evaluate(seal, seen, pin, nonce, commitment(xs), len(xs))
    except ValueError:
        raise StoreError(
            "Нет подтверждения состояния. Нужен свежий подписанный ответ "
            "сервиса для этой версии и этих входов."
        ) from None
