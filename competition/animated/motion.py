"""Object animation timing for the editable ODP defense deck."""

from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite
from xml.etree import ElementTree as ET

_NS = {
    "anim": "urn:oasis:names:tc:opendocument:xmlns:animation:1.0",
    "presentation": "urn:oasis:names:tc:opendocument:xmlns:presentation:1.0",
    "smil": "urn:oasis:names:tc:opendocument:xmlns:smil-compatible:1.0",
    "svg": "urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0",
    "xml": "http://www.w3.org/XML/1998/namespace",
}
_PRESETS = {
    "appear": "ooo-entrance-appear",
    "fade": "ooo-entrance-fade-in",
    "wipe": "ooo-entrance-wipe",
    "move": "libo-motionpath-polygon",
}
_TRANSITIONS = {"fade": ("fade", "crossfade"), "wipe": ("barWipe", "leftToRight")}


@dataclass(frozen=True)
class Cue:
    """A page-relative animation with an optional number of forward motion steps."""

    target: str
    effect: str
    at: float
    duration: float
    dx: float = 0
    dy: float = 0
    forward_steps: int = 1


def _qualified(name: str) -> str:
    prefix, local_name = name.split(":", 1)
    return f"{{{_NS[prefix]}}}{local_name}"


def _add(parent: ET.Element, tag: str, attrs: dict[str, str]) -> ET.Element:
    return ET.SubElement(parent, _qualified(tag), {_qualified(k): v for k, v in attrs.items()})


def _seconds(value: float) -> str:
    return f"{value:.5f}".rstrip("0").rstrip(".") + "s"


def add_timing(page: ET.Element, cues: Sequence[Cue]) -> None:
    """Play one group automatically and leave the drawn objects at their final state."""
    if not cues:
        return

    ids = {element.get(_qualified("xml:id")) for element in page.iter()}
    for cue in cues:
        if cue.target not in ids:
            raise ValueError(f"Animation target {cue.target!r} is missing from its page")
        if cue.effect not in _PRESETS:
            raise ValueError(f"Unknown animation effect {cue.effect!r}")
        duration = 0.001 if cue.effect == "appear" else cue.duration
        if not (isfinite(cue.at) and isfinite(duration) and cue.at >= 0 and duration >= 0.001):
            raise ValueError(f"Invalid animation timing for {cue.target!r}")
        if cue.effect == "move" and (type(cue.forward_steps) is not int or cue.forward_steps < 1):
            raise ValueError(f"Invalid forward motion step count for {cue.target!r}")
        total_duration = duration * cue.forward_steps if cue.effect == "move" else duration
        if cue.at + total_duration > 3.0 + 1e-9:
            raise ValueError(f"Animation exceeds 3 seconds for {cue.target!r}")
        if cue.effect == "move" and not (
            isfinite(cue.dx) and isfinite(cue.dy) and (cue.dx or cue.dy)
        ):
            raise ValueError(f"Invalid motion displacement for {cue.target!r}")

    root = ET.Element(
        _qualified("anim:par"), {_qualified("presentation:node-type"): "timing-root"}
    )
    sequence = _add(root, "anim:seq", {"presentation:node-type": "main-sequence"})
    trigger = _add(sequence, "anim:par", {
        "smil:begin": "0s", "presentation:node-type": "after-previous",
    })
    group = _add(trigger, "anim:par", {"smil:begin": "0s", "smil:fill": "hold"})

    for cue in sorted(cues, key=lambda item: (item.at, item.effect == "move")):
        attrs = {
            "smil:begin": _seconds(cue.at),
            "smil:fill": "hold",
            "presentation:node-type": "with-previous",
            "presentation:preset-class": "motion-path" if cue.effect == "move" else "entrance",
            "presentation:preset-id": _PRESETS[cue.effect],
        }
        if cue.effect == "wipe":
            attrs["presentation:preset-sub-type"] = "from-left"
        effect = _add(group, "anim:par", attrs)
        target = {
            "smil:begin": "0s",
            "smil:targetElement": cue.target,
            "smil:fill": "hold",
        }
        if cue.effect == "move":
            # The ODF shape is authored at the destination so PDF export matches playback.
            points = [(-cue.dx * cue.forward_steps, -cue.dy * cue.forward_steps)]
            points.extend(
                (-cue.dx * step, -cue.dy * step)
                for step in range(cue.forward_steps - 1, -1, -1)
            )
            path = "M " + " L ".join(f"{x:.7f} {y:.7f}" for x, y in points)
            _add(effect, "anim:animateMotion", target | {
                "smil:dur": _seconds(cue.duration * cue.forward_steps),
                "smil:decelerate": "0.55",
                "smil:repeatCount": "1",
                "svg:path": path,
            })
            continue

        # Impress sees the first visibility change and hides the shape until it starts.
        _add(effect, "anim:set", target | {
            "smil:dur": "0.001s", "smil:attributeName": "visibility", "smil:to": "visible",
        })
        if cue.effect in _TRANSITIONS:
            filter_type, subtype = _TRANSITIONS[cue.effect]
            _add(effect, "anim:transitionFilter", target | {
                "smil:dur": _seconds(cue.duration),
                "smil:type": filter_type,
                "smil:subtype": subtype,
            })

    notes = page.find(_qualified("presentation:notes"))
    page.insert(list(page).index(notes) if notes is not None else len(page), root)
