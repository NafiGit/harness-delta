import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

import harness_delta as hd

HERE = os.path.dirname(os.path.abspath(__file__))


def example(name):
    return hd.load(os.path.join(HERE, "examples", f"nano-{name}.json"))


def run(**overrides):
    base = {"model": "m", "harness": "h1", "composite": 50,
            "subscores": {"a": 50, "b": 50}, "cost_per_task_usd": 1.0,
            "tokens_per_task": 1000, "minutes_per_task": 10}
    base.update(overrides)
    return base


def codes(before, after, **kwargs):
    return [f["code"] for f in hd.compare(before, after, **kwargs)["flags"]]


def cli(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        status = hd.main(list(args))
    return status, out.getvalue(), err.getvalue()


class DeltaMath(unittest.TestCase):
    def setUp(self):
        self.r = hd.compare(example("before"), example("after"))

    def test_composite_and_subscores(self):
        self.assertEqual(self.r["composite"]["delta"], 11)
        self.assertAlmostEqual(self.r["composite"]["pct"], 11 / 31 * 100)
        self.assertEqual({s["name"]: s["delta"] for s in self.r["subscores"]},
                         {"FrontierCode": 4, "Terminal-Bench": 14, "SWE-Atlas": 14})

    def test_spend(self):
        self.assertEqual(self.r["cost_per_task_usd"]["delta"], 0.07)
        self.assertAlmostEqual(self.r["cost_per_task_usd"]["pct"], 20)
        self.assertEqual(self.r["tokens_per_task"]["delta"], 5_600_000)
        self.assertAlmostEqual(self.r["tokens_per_task"]["pct"], 5.6 / 17.6 * 100)

    def test_zero_baseline_has_no_percent(self):
        self.assertEqual(hd.change(0, 5), {"before": 0, "after": 5, "delta": 5, "pct": None})


class CostPerPoint(unittest.TestCase):
    def test_sample(self):
        r = hd.compare(example("before"), example("after"))
        self.assertAlmostEqual(r["cost_per_point_gained_usd"], 0.07 / 11)
        self.assertAlmostEqual(r["cost_per_point_usd"]["before"], 0.35 / 31)
        self.assertAlmostEqual(r["cost_per_point_usd"]["after"], 0.01)

    def test_undefined_without_gain(self):
        for score in (50, 40):
            r = hd.compare(run(), run(composite=score, cost_per_task_usd=2))
            self.assertIsNone(r["cost_per_point_gained_usd"])

    def test_negative_when_cheaper_and_better(self):
        r = hd.compare(run(), run(composite=60, cost_per_task_usd=0.5))
        self.assertEqual(r["cost_per_point_gained_usd"], -0.05)


class Flags(unittest.TestCase):
    def test_sample_flags(self):
        self.assertEqual(codes(example("before"), example("after")),
                         ["score_up_cost_up", "score_up_tokens_up"])

    def test_threshold_is_inclusive_and_adjustable(self):
        before, after = example("before"), example("after")  # cost +20% exactly
        self.assertIn("score_up_cost_up", codes(before, after, threshold=20))
        self.assertNotIn("score_up_cost_up", codes(before, after, threshold=21))

    def test_spend_up_without_gain(self):
        self.assertEqual(codes(run(), run(cost_per_task_usd=2, tokens_per_task=2000)),
                         ["cost_up_no_gain", "tokens_up_no_gain"])

    def test_rise_from_zero(self):
        self.assertIn("score_up_cost_up",
                      codes(run(cost_per_task_usd=0), run(composite=60)))

    def test_single_subscore_carries_gains(self):
        after = run(composite=60, subscores={"a": 70, "b": 50})
        self.assertEqual(codes(run(), after), ["single_subscore_gain"])
        after = run(composite=60, subscores={"a": 58, "b": 52})  # exactly 80%
        self.assertEqual(codes(run(), after), ["single_subscore_gain"])
        after = run(composite=60, subscores={"a": 60, "b": 60})
        self.assertEqual(codes(run(), after), [])

    def test_one_subscore_alone_is_not_concentration(self):
        self.assertEqual(codes(run(subscores={"a": 1}),
                               run(composite=60, subscores={"a": 9})), [])

    def test_weights_changed_on_either_side(self):
        for before, after in ((run(weights_changed=True), run()),
                              (run(), run(weights_changed=True))):
            self.assertEqual(codes(before, after), ["weights_changed"])
            self.assertTrue(hd.compare(before, after)["weights_changed"])
        self.assertEqual(codes(run(weights_changed=False), run()), [])

    def test_not_like_for_like(self):
        self.assertEqual(codes(run(), run(model="other")), ["model_changed"])
        self.assertEqual(codes(run(), run(subscores={"a": 50})), ["subscores_mismatch"])
        self.assertEqual(codes(run(), run(composite=40)), ["score_down"])


class OptionalFields(unittest.TestCase):
    def test_empty_objects(self):
        r = hd.compare({}, {})
        self.assertIsNone(r["composite"]["delta"])
        self.assertIsNone(r["cost_per_point_gained_usd"])
        self.assertEqual(r["subscores"], [])
        self.assertEqual(r["flags"], [])
        for style in ("text", "markdown", "json"):
            self.assertTrue(hd.render(r, style))

    def test_null_minutes(self):
        r = hd.compare(example("before"), example("after"))
        self.assertEqual(r["minutes_per_task"],
                         {"before": None, "after": 26.5, "delta": None, "pct": None})
        self.assertIn("minutes_per_task", r["notes"][0])

    def test_unknown_key_is_reported(self):
        r = hd.compare(run(cost_usd=1), run())
        self.assertIn("cost_usd", " ".join(r["notes"]))

    def test_invalid_values(self):
        for bad in (run(composite="50"), run(composite=True), run(composite=float("nan")),
                    run(cost_per_task_usd=-1), run(tokens_per_task=10 ** 400),
                    run(subscores=[1]), run(weights_changed="no"), run(model=3), []):
            with self.assertRaises(hd.InputError):
                hd.compare(bad, run())


class Cli(unittest.TestCase):
    def test_json_output(self):
        status, out, _ = cli("demo", "--format", "json")
        self.assertEqual(status, 0)
        data = json.loads(out)
        self.assertEqual(data["composite"]["delta"], 11)
        self.assertEqual(data, hd.compare(example("before"), example("after")))

    def test_text_and_markdown(self):
        for style, expected in (("text", "Red flags:"),
                                ("markdown", "| Composite | 31 | 42 | +11 |")):
            status, out, _ = cli("demo", "--format", style)
            self.assertEqual(status, 0)
            self.assertIn(expected, out)
            self.assertIn("reported figures", out)

    def test_markdown_escapes_names(self):
        r = hd.compare(run(subscores={"a|b\nc": 1}), run(subscores={"a|b\nc": 2}))
        self.assertIn(r"| a\|b c | 1 | 2 |", hd.render(r, "markdown"))

    def test_bad_input_exits_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = os.path.join(tmp, "bad.json")
            with open(bad, "w") as handle:
                handle.write("not json")
            for path in (bad, os.path.join(tmp, "missing.json")):
                status, out, err = cli("compare", path, path)
                self.assertEqual((status, out), (2, ""))
                self.assertIn("error:", err)


class WebPage(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(HERE, "index.html"), encoding="utf-8") as handle:
            self.html = handle.read()

    def script(self, name):
        return re.search(rf'<script id="{name}">(.*?)</script>', self.html, re.S).group(1)

    def test_prefill_matches_examples(self):
        for side in ("before", "after"):
            found = re.search(rf'<textarea id="{side}"[^>]*>(.*?)</textarea>', self.html, re.S)
            self.assertEqual(json.loads(found.group(1)), example(side))

    def test_self_contained(self):
        self.assertNotRegex(self.html, r"https?://|<link|<script[^>]+src=|@import")

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_javascript_matches_python(self):
        cases = [
            (example("before"), example("after"), 15),
            (example("after"), example("before"), 15),
            ({}, {}, 15),
            (run(), run(composite=60, subscores={"a": 70, "b": 50}, weights_changed=True), 15),
            (run(cost_per_task_usd=0), run(model="x", cost_per_task_usd=2, extra=1), 15),
            (run(), run(subscores={"__proto__": 1, "constructor": 2}), 0),
        ]
        program = self.script("logic") + (
            "\nconst cases = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
            "\nconsole.log(JSON.stringify(cases.map(c => compare(...c))));")
        proc = subprocess.run(["node", "-e", program], input=json.dumps(cases),
                              capture_output=True, text=True, check=True, timeout=30)
        for case, got in zip(cases, json.loads(proc.stdout)):
            self.assertEqual(got, hd.compare(*case))


if __name__ == "__main__":
    unittest.main()
