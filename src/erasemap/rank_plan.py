"""Select eight requests without access to calibration or evaluated copies."""

from erasemap.label_design import choose as cover
from erasemap.label_shadow import shadow_plan


def choose(table: list[list[int]], pool: list[list[int]]) -> dict[str, list[int]]:
    if len(table) != 32 or len(pool) != 3:
        raise ValueError("Expected eight designs and three proxy pools")
    n = len(table[0])
    if (
        n < 8
        or any(len(r) != n for r in table)
        or list(dict.fromkeys(i for group in pool for i in group)) != list(range(n))
    ):
        raise ValueError("Wrong design grid")
    anchors = list(dict.fromkeys(pool[2]))[:8]
    bracket = list(dict.fromkeys(pool[1] + pool[2]))[:8]
    if len(anchors) != 8:
        raise ValueError("Need eight distinct anchors")
    greedy = shadow_plan(table[:8], table[8:])["shadow3"][:8]
    cuts = []
    for col in zip(*table, strict=True):
        cuts.append(
            sum(1 << j for j, y in enumerate(col[8:]) if y != col[0])
            if len(set(col[:8])) == 1
            else 0
        )
    preferred = [i for i in cover(cuts, 8, 3)[0] if cuts[i]]
    return dict(
        plain=anchors,
        bracket=bracket,
        greedy=greedy,
        agree=list(dict.fromkeys(preferred + greedy))[:8],
    )
