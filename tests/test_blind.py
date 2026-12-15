import json
from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch

from erasemap import publication
from scripts import blind, verify_plan

CYCLE = dict(id="cycle", old=[[8, 6], [6, 8]], clean=[[4, 2], [2, 4]], k=1)
MIXED = dict(id="mixed", old=[[8, 6], [8, 1], [0, 1]], clean=[[4, 2], [7, 0], [1, 0]], k=1)
RAW = json.dumps([CYCLE, MIXED]).encode()


def digest(data):
    return sha256(data).hexdigest()


class TestBlind(TestCase):
    def setUp(self):
        self.commit = digest(blind.precommit(RAW))
        self.pred = blind.predict(RAW, self.commit)
        self.frozen = digest(self.pred)

    def test_stages_and_widths(self):
        with patch.object(verify_plan, "oracle", side_effect=AssertionError):
            with patch.object(publication, "schedule", side_effect=AssertionError):
                manifest = blind.precommit(RAW)
                self.assertEqual(digest(manifest), self.commit)
                self.assertEqual(json.loads(manifest)["inputs"], digest(RAW))
            self.assertEqual(blind.predict(RAW, self.commit), self.pred)
        with (
            patch.object(publication, "schedule", side_effect=AssertionError),
            patch.object(verify_plan, "schedule", side_effect=AssertionError),
        ):
            report = blind.score(RAW, self.pred, self.commit, self.frozen)
        self.assertEqual(report["verdict"], "PASS")
        self.assertEqual(report["eligible"], 4)
        self.assertEqual(report["excluded"], 1)
        self.assertEqual(report["vulnerable"], 3)
        self.assertEqual(report["controls"], 1)
        widths = [(r["id"], r["predicted"], r["required"]) for r in report["records"]]
        self.assertEqual(widths, [("cycle", 2, 2), ("mixed", 1, 1)])

    def test_excluded_and_unchanged_cases_stay_in_report(self):
        unchanged = dict(id="tie", old=[[1, 1]], clean=[[1, 1]], k=1)
        excluded = dict(unchanged, id="swap", clean=[[0, 1]])
        raw = json.dumps([CYCLE, unchanged, excluded]).encode()
        commit = digest(blind.precommit(raw))
        pred = blind.predict(raw, commit)
        report = blind.score(raw, pred, commit, digest(pred))
        self.assertEqual(report["eligible_cases"], 2)
        self.assertEqual([r["required"] for r in report["records"]], [2, 0, 1])

    def test_pins_and_raw_bytes(self):
        for module in (publication, verify_plan, blind):
            with self.subTest(module=module), patch.object(module, "__file__", __file__):
                with self.assertRaises(ValueError):
                    blind.predict(RAW, self.commit)
                with self.assertRaises(ValueError):
                    blind.score(RAW, self.pred, self.commit, self.frozen)
        with self.assertRaises(ValueError):
            blind.predict(RAW + b" ", self.commit)
        with self.assertRaises(ValueError):
            blind.score(RAW + b" ", self.pred, self.commit, self.frozen)
        with self.assertRaises(ValueError):
            blind.score(RAW, self.pred + b" ", self.commit, self.frozen)

    def test_bad_inputs_and_labels(self):
        for cases in (
            [],
            [CYCLE, CYCLE],
            [dict(CYCLE, id=" ")],
            [dict(CYCLE, id=1)],
            [dict(CYCLE, expected=2)],
            [dict(CYCLE, k=True)],
            [dict(CYCLE, k=3)],
            [dict(CYCLE, old=[[0]])],
            [dict(CYCLE, old=[[True, 2]] * 2)],
            [dict(CYCLE, clean=[[0, float("inf")]] * 2)],
            [dict(CYCLE, old=[[0] * 10], clean=[[1] * 10])],
        ):
            with self.subTest(cases=cases), self.assertRaises(ValueError):
                blind.precommit(json.dumps(cases).encode())
        with self.assertRaisesRegex(ValueError, "Duplicate key"):
            blind.precommit(RAW.replace(b'"id":', b'"id":"hidden","id":'))

    def reject(self, raw):
        # Even a bad plan frozen before scoring must fail on its merits.
        with self.assertRaises(ValueError):
            blind.score(RAW, raw, self.commit, digest(raw))

    def test_exact_coverage(self):
        first, second = json.loads(self.pred)["results"]
        for rows in (
            [],
            [first],
            [first, first],
            [first, second, second],
            [second, first],
            [first, dict(second, id="other")],
            [first, None],
        ):
            with self.subTest(rows=rows):
                self.reject(json.dumps(dict(commit=self.commit, results=rows)).encode())
        self.reject(self.pred.replace(self.commit.encode(), b"0" * 64))
        self.reject(self.pred.replace(b'"id":', b'"id":"other","id":'))

    def test_false_alarm_omission_wrong_width_and_unsafe_order(self):
        for change in (
            dict(vulnerable=[0, 1]),
            dict(vulnerable=[]),
            dict(excluded=[]),
            dict(included=[0, 1, 2]),
            dict(included=[False, True]),
            dict(groups=[[0], [1]]),
            dict(groups=[[0, 1]]),
            dict(groups=[[1]]),
            dict(groups=[[1], [0], [1]]),
            dict(groups=[[1.0], [0]]),
            dict(required=1),
        ):
            with self.subTest(change=change):
                doc = json.loads(self.pred)
                doc["results"][1].update(change)
                self.reject(json.dumps(doc).encode())

    def test_no_vacuous_success(self):
        for clean in ([[1, 2]], [[2, 1]], [[3, 0]]):
            raw = json.dumps([dict(id="x", old=[[2, 1]], clean=clean, k=1)]).encode()
            commit = digest(blind.precommit(raw))
            pred = blind.predict(raw, commit)
            with self.subTest(clean=clean), self.assertRaisesRegex(ValueError, "Insufficient"):
                blind.score(raw, pred, commit, digest(pred))
