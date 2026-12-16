"""Symbolic check for one four-query family. Only Python and the z3 executable."""

import argparse
import subprocess
from collections import defaultdict
from itertools import permutations

# Standalone transcription of the example on page 34. No planner or graph imports.
OLD = ((5, 7, 9, 9), (8, 9, 0, 7), (9, 8, 7, 0), (9, 7, 9, 7))
NEW = ((1, 1, 4, 6), (8, 4, 0, 1), (4, 8, 1, 0), (4, 2, 4, 2))
COLUMNS = tuple(range(4))


def charged(order, path):
    """Replace entries in physical ID order specified by path. Charge only once."""

    def top(row):
        # Pairs compare lexicographically, smaller physical ID wins on equality.
        return {p for _, p in sorted((-score, p) for p, score in enumerate(row))[:2]}

    result = []
    for price, old, new in zip("abcd", OLD, NEW, strict=True):
        current = [old[i] for i in order]
        original = top(current)
        for j in path:
            current[j] = new[order[j]]
            if top(current) != original:
                result.append(price)
                break
    return "(+ 0 " + " ".join(result) + ")" if result else "0"


def encode(order, *, simplified="claim"):
    """Enumerate paths, symbolically keep the cheapest eligible prefix for each subset."""
    if tuple(sorted(order)) != COLUMNS:
        raise ValueError("Physical identifiers must be a permutation")
    out = ["(set-logic QF_LRA)", "(define-fun win () Bool true)"]
    for v in "abcd":
        out.extend([f"(declare-const {v} Real)", f"(assert (> {v} 0))"])

    groups = defaultdict(list)
    for n in range(1, 5):
        for path in permutations(COLUMNS, n):
            code = "".join(map(str, path))
            groups[frozenset(path)].append(code)
            out.append(f"(define-fun c{code} () Real {charged(order, path)})")
    for peers in groups.values():
        for p in peers:
            # A prefix survives iff its parent survives and it beats every eligible peer.
            terms = [f"win{p[:-1]}"]
            for q in peers:
                if q != p:
                    cmp = "<=" if p < q else "<"
                    terms.append(f"(=> win{q[:-1]} ({cmp} c{p} c{q}))")
            out.append(f"(define-fun win{p} () Bool (and {' '.join(terms)}))")

    final = groups[frozenset(COLUMNS)]
    tied = "true" if order.index(1) < order.index(3) else "false"
    out += [
        "(define-fun min2 ((x Real) (y Real)) Real (ite (<= x y) x y))",
        "(define-fun optimum () Real (min2 a (+ b c)))",
        f"(define-fun lost () Bool (or (< b a) (and (= a b) {tied})))",
        "(define-fun claim () Real (ite lost (min2 (+ b c) (+ a (min2 b d))) a))",
        "(define-fun actual () Real (+ " + " ".join(f"(ite win{p} c{p} 0)" for p in final) + "))",
    ]
    # First check a realizable witness, then seek ANY counterexample to the claims.
    # In particular, inconsistent premises or an empty candidate set must not pass.
    out.extend(
        [
            "(push)",
            "(assert (and (= a 3) (= b 2) (= c 2) (= d 5) (= actual 4)))",
            "(check-sat)",
            "(pop)",
        ]
    )
    tests = [
        "(= 1 (+ " + " ".join(f"(ite win{p} 1 0)" for p in final) + "))",
        "(or " + " ".join(f"(= c{p} optimum)" for p in final) + ")",
        *(f"(>= c{p} optimum)" for p in final),
        f"(= actual {simplified})",
        "(= (> actual optimum) (and lost (< a (+ b c))))",
        "(<= actual (* 2 optimum))",
    ]
    out.extend(["(assert (not (and " + " ".join(tests) + ")))", "(check-sat)"])
    return "\n".join(out) + "\n"


def solve(program):
    return subprocess.run(
        ["z3", "-in"], input=program, capture_output=True, text=True, timeout=12, check=True
    ).stdout.split()


def cvc(program):
    import cvc5

    tm = cvc5.TermManager()
    solver = cvc5.Solver(tm)
    solver.setOption("incremental", "true")
    solver.setOption("tlimit-per", "12000")
    parser = cvc5.InputParser(solver)
    parser.setStringInput(cvc5.InputLanguage.SMT_LIB_2_6, program, "cost")
    out = []
    while True:
        cmd = parser.nextCommand()
        if cmd.isNull():
            return out
        out.extend(cmd.invoke(solver, parser.getSymbolManager()).split())


def prove(engine=solve):
    for order in permutations(COLUMNS):
        answer = engine(encode(order))
        if answer != ["sat", "unsat"]:
            raise ValueError((order, answer))
    # Deliberately claim the simplified algorithm always attains optimum.
    if engine(encode(COLUMNS, simplified="optimum")) != ["sat", "sat"]:
        raise ValueError("Expected a counterexample to the negative control")
    print("24/24 permutations: witness SAT, contradiction UNSAT. False claim SAT.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--emit", metavar="ORDER", help="Print SMT-LIB for e.g. 0132")
    parser.add_argument("--cvc5", action="store_true", help="Requires cvc5==1.5.0")
    args = parser.parse_args()
    if args.emit is not None:
        print(encode(tuple(map(int, args.emit))), end="")
    else:
        prove(cvc if args.cvc5 else solve)
