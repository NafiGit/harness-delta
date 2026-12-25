# harness-delta

A coding-agent benchmark score belongs to a **model + harness pair**, not to the model alone. When you change the harness, a higher composite score does not say what it cost, which benchmarks moved, or whether the two numbers are even comparable.

harness-delta takes a before run and an after run of the same model and reports:

- composite and per-subscore deltas
- extra cost per task for each composite point gained
- change in cost, tokens and minutes per task
- red flags that should stop you from reading the score delta at face value

Python 3 standard library only. No dependencies.

![harness-delta comparing the reported Nano before and after runs, with red flags for cost and token rises](docs/harness-delta-demo.png)

The screenshot shows reported sample data only: Artificial Analysis Coding Agent Index figures via the Mistral announcement of Dec 24, 2026.

## Usage

```sh
python3 harness_delta.py compare before.json after.json
python3 harness_delta.py compare before.json after.json --format markdown
python3 harness_delta.py compare before.json after.json --format json
python3 harness_delta.py compare before.json after.json --threshold 25
python3 harness_delta.py demo
```

`--format` is `text` (default), `markdown` or `json`. `--threshold` is the percent rise in cost or tokens that raises a flag (default 15). The exit status is 0 when a comparison is printed, flags or not, and 2 for bad input or arguments.

`index.html` is a self-contained page with the same comparison: open it from disk, paste or edit the two JSON objects, and click Compare. It is prefilled with the reported sample data.

## Input schema

One JSON object per run:

```json
{
  "model": "Nano",
  "harness": "after (reported)",
  "weights_changed": false,
  "composite": 42,
  "subscores": {"FrontierCode": 23, "Terminal-Bench": 40, "SWE-Atlas": 62},
  "cost_per_task_usd": 0.42,
  "tokens_per_task": 23200000,
  "minutes_per_task": 26.5
}
```

| Field | Type | Meaning |
|---|---|---|
| `model` | string | Model name. Compared exactly, after trimming spaces. |
| `harness` | string | Harness name or version. |
| `weights_changed` | boolean | Set `true` on either run if the model weights changed between the two runs, so the comparison is not a pure harness change. |
| `composite` | number | Headline index score. |
| `subscores` | object of name to number | Per-benchmark scores. Names are matched exactly. |
| `cost_per_task_usd` | number, 0 or higher | |
| `tokens_per_task` | number, 0 or higher | |
| `minutes_per_task` | number, 0 or higher | |

Every field is optional and may be `null`. A value missing on either side gives an `n/a` delta, never zero. Unknown keys are ignored and listed in the notes, so typos show up. Wrong types are errors.

## Cost per point

- **Extra cost per task for each composite point gained** = cost delta / composite delta. It is `n/a` unless the composite went up. A negative value means the new run scored higher and cost less.
- **Cost per task divided by composite** is shown for each run separately. It is a rough ratio: index points are not units of work.

## Red flags

| Code | Raised when |
|---|---|
| `score_up_cost_up` | Composite rose and cost per task rose by at least the threshold. |
| `score_up_tokens_up` | Composite rose and tokens per task rose by at least the threshold. |
| `cost_up_no_gain` | Composite did not rise and cost rose by at least the threshold. |
| `tokens_up_no_gain` | Composite did not rise and tokens rose by at least the threshold. |
| `score_down` | Composite fell. |
| `single_subscore_gain` | With two or more shared subscores, one holds at least 80% of the summed subscore gains. Not raised if the composite is known and did not rise. |
| `weights_changed` | Either run sets `weights_changed`. The composite delta is not a pure harness comparison. |
| `subscores_mismatch` | A subscore has a value on only one side. |
| `model_changed` | The two runs name different models. |

A rise from a zero baseline has no percentage and always meets the threshold.

## Sample output

The sample figures are reported values from the Artificial Analysis Coding Agent Index, via the Mistral announcement of Dec 24 2026. This project has not independently verified them. The harness names are placeholders.

`python3 harness_delta.py demo`

```text
Sample: reported figures, Artificial Analysis Coding Agent Index, via Mistral announcement (Dec 24 2026).

Model: Nano | Harness: before (reported) -> after (reported)

Metric               Before  After   Delta  Change
Composite                31     42     +11  +35.5%
FrontierCode             19     23      +4  +21.1%
Terminal-Bench           26     40     +14  +53.8%
SWE-Atlas                48     62     +14  +29.2%
Cost per task (USD)   $0.35  $0.42  +$0.07  +20.0%
Tokens per task       17.6M  23.2M   +5.6M  +31.8%
Minutes per task        n/a   26.5     n/a     n/a

Extra cost per task for each composite point gained: $0.006364
Cost per task divided by composite: $0.01129 before, $0.01 after

Red flags:
  ! [score_up_cost_up] Score rose, but cost per task also rose 20.0%.
  ! [score_up_tokens_up] Score rose, but tokens per task also rose 31.8%.

Notes:
  - No delta (value missing on one or both sides): minutes_per_task.
```

## Limits

- It compares two single figures per metric. It has no variance, confidence intervals or repeated runs, so it cannot tell a real gain from noise.
- It does not run benchmarks or agents. It only reads the numbers you give it.
- It does not recompute the composite or know the index weights. It relies on `weights_changed` for that, and leaving it out does not prove the weights stayed the same.
- It cannot tell that the model is truly identical (sampling settings, reasoning effort, snapshot date). It only compares the `model` strings.
- The 15% and 80% thresholds are judgment calls, not statistical tests. Only the first can be changed from the command line.
- Cost depends on the prices and caching in effect for each run. A price change between runs looks like a harness effect.

## Tests

```sh
python3 -m unittest -v
```

One test checks that the JavaScript in `index.html` returns the same results as the Python code. It is skipped if `node` is not installed.

## License

MIT, see `LICENSE`.
