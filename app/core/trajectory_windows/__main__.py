"""Analyze one trajectory file. No lamp inputs. UTC millisecond input required."""

import argparse, csv, gzip, json
from pathlib import Path
from .reconstruct import infer, predict

from .patterns import intervals, patterns


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with (
        gzip.open(args.input, "rt")
        if str(args.input).endswith(".gz")
        else args.input.open()
    ) as f:
        rows = json.load(f)
    if not isinstance(rows, list):
        parser.error("expected a JSON list of vehicle tracks")
    m = infer(rows)
    dest = args.output
    dest.mkdir(exist_ok=True, parents=True)
    (dest / "estimate.json").write_text(
        json.dumps(m, indent=2, ensure_ascii=False, allow_nan=False)
    )
    if m.get("to", 0) - m.get("from", 0) > 86400:
        parser.error("split recordings longer than one day before exporting CSV")
    times = range(m.get("from", 0), m.get("to", 0) + 1)
    for strict, name in [(False, "estimate"), (True, "cautious")]:
        a = predict(m, times, strict)
        a.to_csv(dest / (name + ".csv"), index_label="unix_s")
        patterns(a).to_csv(dest / (name + "_patterns.csv"), index=False)
        with (dest / (name + "_intervals.csv")).open("w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(
                (
                    "from_s",
                    "to_s_exclusive",
                    "likely_green",
                    "likely_not_green",
                    "unknown",
                )
            )
            writer.writerows(intervals(a))
    print(m["status"], m.get("timing"), "movements", len(m["movements"]))


if __name__ == "__main__":
    main()
