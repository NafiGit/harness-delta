#!/usr/bin/env python3
"""Compare two benchmark runs of the same model under different harnesses."""
import argparse
import json
import os
import sys

METRICS = (
    ("cost_per_task_usd", "Cost per task (USD)"),
    ("tokens_per_task", "Tokens per task"),
    ("minutes_per_task", "Minutes per task"),
)
KNOWN_KEYS = {"model", "harness", "weights_changed", "composite", "subscores",
              *(key for key, _ in METRICS)}
DEFAULT_THRESHOLD = 15.0   # percent rise in cost or tokens that counts as "a lot"
DOMINANT_SHARE = 0.8       # share of all subscore gains that counts as "carrying"
MAX_NUMBER = 1e15
HEADERS = ["Metric", "Before", "After", "Delta", "Change"]
HERE = os.path.dirname(os.path.abspath(__file__))


class InputError(ValueError):
    pass


def _number(value, where, allow_negative=True):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InputError(f"{where} must be a number or null")
    if not -MAX_NUMBER <= value <= MAX_NUMBER:  # also rejects NaN and Infinity
        raise InputError(f"{where} must be finite and within +/-1e15")
    if value < 0 and not allow_negative:
        raise InputError(f"{where} must not be negative")
    return value


def validate(run, label="run"):
    """Return a normalised copy of one run. Absent and null fields become None."""
    if not isinstance(run, dict):
        raise InputError(f"{label}: top level must be a JSON object")
    out = {}
    for key in ("model", "harness"):
        value = run.get(key)
        if value is not None and not isinstance(value, str):
            raise InputError(f"{label}.{key} must be a string")
        out[key] = (value or "").strip() or None
    weights = run.get("weights_changed")
    if weights is not None and not isinstance(weights, bool):
        raise InputError(f"{label}.weights_changed must be true or false")
    out["weights_changed"] = bool(weights)
    out["composite"] = _number(run.get("composite"), f"{label}.composite")
    subscores = run.get("subscores")
    if subscores is None:
        subscores = {}
    if not isinstance(subscores, dict):
        raise InputError(f"{label}.subscores must be an object of name: number")
    out["subscores"] = {name: _number(v, f"{label}.subscores.{name}")
                        for name, v in subscores.items()}
    for key, _ in METRICS:
        out[key] = _number(run.get(key), f"{label}.{key}", allow_negative=False)
    out["unknown_keys"] = sorted(set(run) - KNOWN_KEYS)
    return out


def _clean(value):
    """Strip binary floating point noise (0.42 - 0.35 -> 0.07)."""
    return None if value is None else round(value, 10)


def change(before, after):
    delta = pct = None
    if before is not None and after is not None:
        delta = _clean(after - before)
        if before != 0:
            pct = _clean((after - before) / abs(before) * 100)
    return {"before": before, "after": after, "delta": delta, "pct": pct}


def compare(before_run, after_run, threshold=DEFAULT_THRESHOLD):
    b = validate(before_run, "before")
    a = validate(after_run, "after")
    flags, notes = [], []

    def flag(code, message):
        flags.append({"code": code, "message": message})

    composite = change(b["composite"], a["composite"])
    names = list(b["subscores"]) + [n for n in a["subscores"] if n not in b["subscores"]]
    subscores = [{"name": n, **change(b["subscores"].get(n), a["subscores"].get(n))}
                 for n in names]
    metrics = {key: change(b[key], a[key]) for key, _ in METRICS}
    score_delta = composite["delta"]
    cost_delta = metrics["cost_per_task_usd"]["delta"]

    per_point_gained = None
    if score_delta is not None and score_delta > 0 and cost_delta is not None:
        per_point_gained = _clean(cost_delta / score_delta)

    per_point = {}
    for side, run in (("before", b), ("after", a)):
        score, cost = run["composite"], run["cost_per_task_usd"]
        usable = score is not None and score > 0 and cost is not None
        per_point[side] = _clean(cost / score) if usable else None

    # Is this a like-for-like harness comparison at all?
    if b["model"] is None or a["model"] is None:
        notes.append("Model is missing on one or both sides, so same-model cannot be checked.")
    elif b["model"] != a["model"]:
        flag("model_changed", f"Models differ ({b['model']} vs {a['model']}): "
             "this is not a harness comparison.")
    if b["harness"] is not None and b["harness"] == a["harness"]:
        notes.append("Both runs name the same harness.")
    weights_changed = b["weights_changed"] or a["weights_changed"]
    if weights_changed:
        flag("weights_changed", "Index weights changed: the composite delta is not "
             "a pure harness comparison.")
    uneven = [s["name"] for s in subscores
              if (s["before"] is None) != (s["after"] is None)]
    if uneven:
        flag("subscores_mismatch", "Subscores present on only one side: "
             f"{', '.join(uneven)}. The composites may not measure the same thing.")

    # Outcome versus spend.
    if score_delta is not None and score_delta < 0:
        flag("score_down", "Composite score went down.")
    for key, word in (("cost_per_task_usd", "cost"), ("tokens_per_task", "tokens")):
        m = metrics[key]
        if score_delta is None or m["delta"] is None or m["delta"] <= 0:
            continue
        # pct is None when the baseline was zero: any rise from zero counts.
        if m["pct"] is not None and m["pct"] < threshold - 1e-9:
            continue
        rise = "from zero" if m["pct"] is None else f"{m['pct']:.1f}%"
        if score_delta > 0:
            flag(f"score_up_{word}_up", f"Score rose, but {word} per task also rose {rise}.")
        else:
            flag(f"{word}_up_no_gain",
                 f"{word.capitalize()} per task rose {rise} with no composite gain.")

    shared = [s for s in subscores if s["delta"] is not None]
    gains = [s for s in shared if s["delta"] > 0]
    if len(shared) >= 2 and gains and (score_delta is None or score_delta > 0):
        top = max(gains, key=lambda s: s["delta"])
        share = top["delta"] / sum(s["delta"] for s in gains)
        if share >= DOMINANT_SHARE - 1e-9:
            flag("single_subscore_gain", f"{top['name']} accounts for "
                 f"{share * 100:.0f}% of all subscore gains.")

    missing = [name for name, c in
               [("composite", composite), *((k, metrics[k]) for k, _ in METRICS)]
               if c["delta"] is None]
    if missing:
        notes.append("No delta (value missing on one or both sides): "
                     f"{', '.join(missing)}.")
    for side, run in (("before", b), ("after", a)):
        if run["unknown_keys"]:
            notes.append(f"Ignored unknown keys in {side}: "
                         f"{', '.join(run['unknown_keys'])}.")

    return {
        "model": {"before": b["model"], "after": a["model"]},
        "harness": {"before": b["harness"], "after": a["harness"]},
        "weights_changed": weights_changed,
        "composite": composite,
        "subscores": subscores,
        **metrics,
        "cost_per_point_gained_usd": per_point_gained,
        "cost_per_point_usd": per_point,
        "flags": flags,
        "notes": notes,
    }


def fmt(value, signed=False, unit=""):
    if value is None:
        return "n/a"
    sign = "-" if value < 0 else "+" if signed and value > 0 else ""
    size, suffix = abs(value), ""
    if unit == "tokens":
        for scale, letter in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
            if size >= scale:
                size, suffix = size / scale, letter
                break
    text = f"{size:,.2f}".rstrip("0").rstrip(".") if size >= 100 else f"{size:.4g}"
    return f"{sign}{'$' if unit == 'usd' else ''}{text}{suffix}"


def _one_line(text):
    return " ".join(text.split())


def _rows(result):
    def row(label, c, unit=""):
        pct = "n/a" if c["pct"] is None else f"{c['pct']:+.1f}%"
        return [_one_line(label), fmt(c["before"], unit=unit), fmt(c["after"], unit=unit),
                fmt(c["delta"], True, unit), pct]

    units = {"cost_per_task_usd": "usd", "tokens_per_task": "tokens"}
    rows = [row("Composite", result["composite"])]
    rows += [row(s["name"], s) for s in result["subscores"]]
    rows += [row(label, result[key], units.get(key, "")) for key, label in METRICS]
    return rows


def _summary(result):
    pp = result["cost_per_point_usd"]
    return [
        "Extra cost per task for each composite point gained: "
        + fmt(result["cost_per_point_gained_usd"], unit="usd"),
        "Cost per task divided by composite: "
        f"{fmt(pp['before'], unit='usd')} before, {fmt(pp['after'], unit='usd')} after",
    ]


def _heading(result):
    def pair(key):
        x, y = result[key]["before"] or "?", result[key]["after"] or "?"
        return x if x == y else f"{x} -> {y}"
    return _one_line(f"Model: {pair('model')} | Harness: {pair('harness')}")


def render_text(result):
    table = [HEADERS] + _rows(result)
    widths = [max(len(r[i]) for r in table) for i in range(len(HEADERS))]
    lines = [_heading(result), ""]
    for r in table:
        cells = [r[0].ljust(widths[0])]
        cells += [c.rjust(w) for c, w in zip(r[1:], widths[1:])]
        lines.append("  ".join(cells))
    lines += ["", *_summary(result), "", "Red flags:"]
    lines += [f"  ! [{f['code']}] {_one_line(f['message'])}"
              for f in result["flags"]] or ["  none"]
    if result["notes"]:
        lines += ["", "Notes:"] + [f"  - {_one_line(n)}" for n in result["notes"]]
    return "\n".join(lines)


def render_markdown(result):
    def esc(text):
        text = _one_line(text).replace("\\", "\\\\")
        for char in "|<>*`[]":
            text = text.replace(char, "\\" + char)
        return text

    lines = [f"**{esc(_heading(result))}**", "",
             "| " + " | ".join(HEADERS) + " |",
             "|---|" + "---:|" * (len(HEADERS) - 1)]
    lines += ["| " + " | ".join(esc(c) for c in r) + " |" for r in _rows(result)]
    lines += ["", *(f"- {s}" for s in _summary(result)), "", "**Red flags**", ""]
    lines += [f"- `{f['code']}`: {esc(f['message'])}" for f in result["flags"]] or ["- none"]
    if result["notes"]:
        lines += ["", "**Notes**", ""] + [f"- {esc(n)}" for n in result["notes"]]
    return "\n".join(lines)


def render(result, style):
    if style == "json":
        return json.dumps(result, indent=2, allow_nan=False)
    return (render_markdown if style == "markdown" else render_text)(result)


def load(path):
    try:
        with open(path, encoding="utf-8-sig") as handle:
            return json.load(handle)
    except OSError as exc:
        raise InputError(f"{path}: {exc.strerror}") from exc
    except (ValueError, RecursionError) as exc:
        raise InputError(f"{path}: invalid JSON ({exc})") from exc


def main(argv=None):
    options = argparse.ArgumentParser(add_help=False)
    options.add_argument("--format", choices=("text", "markdown", "json"), default="text")
    options.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD,
                         help="flag cost or token rises of at least this percent (default 15)")
    parser = argparse.ArgumentParser(prog="harness_delta.py", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    cmd = commands.add_parser("compare", parents=[options], help="compare two run files")
    cmd.add_argument("before")
    cmd.add_argument("after")
    commands.add_parser("demo", parents=[options], help="compare the bundled sample")
    args = parser.parse_args(argv)
    if not 0 <= args.threshold <= MAX_NUMBER:
        parser.error("--threshold must be a finite number, 0 or higher")

    if args.command == "demo":
        args.before = os.path.join(HERE, "examples", "nano-before.json")
        args.after = os.path.join(HERE, "examples", "nano-after.json")
    try:
        result = compare(load(args.before), load(args.after), args.threshold)
    except InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.command == "demo" and args.format != "json":
        print("Sample: reported figures, Artificial Analysis Coding Agent Index, "
              "via Mistral announcement (Dec 24 2026).\n")
    print(render(result, args.format))
    return 0


if __name__ == "__main__":
    sys.exit(main())
