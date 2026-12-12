#!/usr/bin/env python3
"""Zip-5M v0.1 hourly CSV client. Python 3.9+, standard library only.

Run without --send to check the file locally. Add --send for hosted inference
on public data. No model download, account or API key is needed.

Input selection guide: https://zipengwu.me/ziptime/access/#tips
Code agent prompt: https://zipengwu.me/ziptime/access/code-agent-prompt.txt
"""
import argparse
import csv
from datetime import datetime, timedelta, timezone
from html import escape
import json
import math
from pathlib import Path
import re
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen

API = "https://zipeng365-ziptime.hf.space/v1/forecast"
LEVELS = [f"p{i:02d}" for i in (1, *range(5, 100, 5), 99)]
HOUR = timedelta(hours=1)


def options():
    p = argparse.ArgumentParser(
        description=__doc__, allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Examples
  python3 ziptime_client.py ziptime_single.csv --targets value --horizon 24
  python3 ziptime_client.py ziptime_panel.csv --targets load,solar --past temperature --known tariff --horizon 24 --time timestamp

Provide a UTF-8 CSV with a header and one row per hour, oldest first.
Use comma-separated column names. Each of up to 8 selected data columns
needs a number between -100000000 and 100000000 for every history row.
For --known append exactly H future rows. Fill the known columns using
only information available at forecast time. Leave targets and past-only
columns empty. Without --known supply historical rows only.

Choose variables by their availability at the forecast cutoff. Try
temperature observations as --past and published opening hours or
holiday flags as --known. Exclude future measurements and later revisions.
Compare one added feature at a time against target history alone on the
same past forecast windows. Keep withheld outcomes local for scoring.
""")
    p.add_argument("csv", type=Path, help="input CSV")
    p.add_argument("--targets", action="append", required=True, help="columns to forecast")
    p.add_argument("--past", action="append", default=[], help="historical covariates")
    p.add_argument("--known", action="append", default=[], help="covariates with history and H future values")
    p.add_argument("--time", help="check ISO timestamps for consecutive hours and infer start (naive times are UTC)")
    p.add_argument("--start", help="UTC timestamp of the first CSV data row, e.g. 2026-01-01T00:00:00")
    p.add_argument("--history", type=int, help="use the last N observations (default up to 8192)")
    p.add_argument("--horizon", type=int, default=64, help="hours to forecast, 1–8192 (default 64)")
    p.add_argument("--out", default="forecast", help="output prefix for .csv and .svg (default forecast)")
    p.add_argument("--send", action="store_true", help="send selected public data and save forecasts")
    args = p.parse_args()
    for role in ("targets", "past", "known"):
        setattr(args, role, [s.strip() for group in getattr(args, role) for s in group.split(",")])
    return args


def utc(value, where):
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2})?(?:Z|[+-][0-9]{2}:[0-9]{2})?", value):
        raise ValueError(f"Use ISO timestamps such as 2026-01-01T00:00:00Z in {where}.")
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if t.tzinfo:
        t = t.astimezone(timezone.utc).replace(tzinfo=None)
    if not 1680 <= t.year <= 2259:
        raise ValueError(f"Year outside 1680–2259 in {where}.")
    return t


def prepare(args):
    targets, past, known = args.targets, args.past, args.known
    names = targets + past + known
    h = args.horizon
    if not 1 <= h <= 8192 or (args.history is not None and not 1 <= args.history <= 8192):
        raise ValueError("History and horizon must be integers from 1 to 8192.")
    if len(names) > 8 or len(names) != len(set(names)) or args.time in names or "" in names:
        raise ValueError("Choose up to 8 different numeric columns, separate from the time column.")
    if any(not name.isprintable() or name[0] in "=+-@" for name in names):
        raise ValueError("Rename columns with control characters or leading spreadsheet operators.")
    start = utc(args.start, "--start") if args.start is not None else None
    with args.csv.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        header = [v.strip() for v in next(reader, [])]
        if not header or "" in header or len(header) != len(set(header)):
            raise ValueError("The CSV needs a header with unique, nonempty names.")
        for name in names + ([args.time] if args.time is not None else []):
            if name not in header:
                raise ValueError(f"Missing column {name!r}.")
        indices = [header.index(name) for name in names]
        time_index = header.index(args.time) if args.time else None
        rows = []
        for i, row in enumerate(reader):
            label = f"row {i + 2}"
            if len(row) != len(header):
                raise ValueError(f"Wrong column count in {label}.")
            if time_index is not None:
                stamp = utc(row[time_index].strip(), label)
                if start is None:
                    start = stamp
                if stamp != start + i * HOUR:
                    raise ValueError(f"Unexpected time in {label}. Check start, order, duplicates and gaps.")
            rows.append([row[j].strip() for j in indices])

    n = len(rows) - (h if known else 0)
    if n < 1:
        raise ValueError("Need history before the forecast. With --known append H future rows.")
    count = min(8192, n) if args.history is None else args.history
    if count > n:
        raise ValueError(f"Requested history exceeds the {n} available hours.")
    columns = [[] for _ in names]
    for i, row in enumerate(rows):
        for j, (name, value) in enumerate(zip(names, row)):
            if i >= n and j < len(targets) + len(past):
                if value:
                    raise ValueError(f"Leave future {name!r} blank in row {i + 2}. Check --horizon.")
                continue
            if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value) or abs(float(value)) > 1e8:
                raise ValueError(f"Missing, invalid or out-of-range number in {name!r}, row {i + 2}.")
            if i >= n - count:
                columns[j].append(float(value))

    a, b = len(targets), len(targets) + len(past)
    body = dict(history=columns[:a], horizon=h, quantiles="all")
    if past:
        body["past_covariates"] = columns[a:b]
    if known:
        body["known_future_covariates"] = columns[b:]
    if start:
        first = start + (n - count) * HOUR
        if first.year > 2259:
            raise ValueError("Selected history starts after 2259.")
        body["start"] = first.isoformat()
    print(f"Targets {targets} | Past {past} | Known {known}")
    print(f"History {count} of {n} hours | Forecast {h} hours | All 21 quantiles")
    for key in ("history", "past_covariates", "known_future_covariates"):
        if key in body:
            print(f"{key} [{len(body[key])} × {len(body[key][0])}]")
    if start:
        origin = first + count * HOUR
        print(f"History UTC {first.isoformat()} to {(origin - HOUR).isoformat()}")
        print(f"Forecast UTC {origin.isoformat()} to {(origin + (h - 1) * HOUR).isoformat()}")
    else:
        print("No timestamps provided. The API assumes a 2026-01-01T00:00:00 UTC start.")
    return body


def forecast(body):
    raw = json.dumps(body, allow_nan=False, separators=(",", ":")).encode()
    if len(raw) > 4 * 1024 * 1024:
        raise ValueError("Request exceeds 4 MiB. Reduce history or column count.")
    req = Request(API, data=raw, headers={"Content-Type": "application/json"})
    with urlopen(req, timeout=180) as response:
        result = json.load(response)
    m, h = len(body["history"]), body["horizon"]
    for k in LEVELS:
        q = result.get(k) if isinstance(result, dict) else None
        if not isinstance(q, list) or len(q) != m:
            raise ValueError(f"Unexpected target count for {k}.")
        for series in q:
            if not isinstance(series, list) or len(series) != h or not all(
                type(x) in (int, float) and math.isfinite(x) for x in series
            ):
                raise ValueError(f"Invalid series for {k}.")
    for a, b in zip(LEVELS, LEVELS[1:]):
        for lo, hi in zip(result[a], result[b]):
            if any(x > y for x, y in zip(lo, hi)):
                raise ValueError(f"Crossing quantiles at {a} and {b}.")
    return result


def chart(targets, body, result):
    h = body["horizon"]
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 {54 + 224 * len(targets)}" font-family="sans-serif" font-size="13" fill="#242338">',
           '<rect width="100%" height="100%" fill="white"/>',
           '<text x="24" y="30" font-size="18" font-weight="bold">Zip-5M v0.1</text>',
           '<text x="230" y="30">History</text><text x="335" y="30" fill="#5142bd">P50 forecast</text>',
           '<rect x="468" y="19" width="20" height="11" fill="#dcd6ff"/><text x="496" y="30">P10–P90 interval</text>']
    for i, name in enumerate(targets):
        past = body["history"][i][-min(168, max(24, h * 2)):]
        lo, mid, hi = [result[k][i] for k in ("p10", "p50", "p90")]
        low, high = min(min(past), min(lo)), max(max(past), max(hi))
        span = high - low or 1
        n = len(past)

        def x(step):
            return 120 + (step + n - 1) * 800 / (n - 1 + h)

        def points(values, first):
            return " ".join(f"{x(step):.2f},{177 - 133 * (v-low)/span:.2f}" for step, v in enumerate(values, first))

        top = points(hi, 1)
        bottom = " ".join(reversed(points(lo, 1).split()))
        svg.extend([f'<g transform="translate(0 {54 + 224 * i})">',
                    f'<text x="24" y="18" font-weight="bold">{escape(name)}</text>',
                    f'<text x="108" text-anchor="end" y="49">{high:.5g}</text>',
                    f'<text x="108" text-anchor="end" y="181">{low:.5g}</text>',
                    '<path d="M120 44H920 M120 177H920" stroke="#e5e4ee"/>',
                    f'<path d="M{x(0):.2f} 32V183" stroke="#918eaf" stroke-dasharray="4 4"/>',
                    f'<polygon points="{top} {bottom}" fill="#dcd6ff" stroke="#dcd6ff" stroke-width="3"/>',
                    f'<polyline points="{points(past, 1-n)}" fill="none" stroke="#242338" stroke-width="2"/>',
                    f'<polyline points="{points([past[-1]] + mid, 0)}" fill="none" stroke="#5142bd" stroke-width="2"/>',
                    f'<text x="120" y="204">Last {n} observations</text>',
                    f'<text x="920" text-anchor="end" y="204">+{h} h</text></g>'])
    return "\n".join(svg + ["</svg>"])


def main():
    args = options()
    body = prepare(args)
    print(f"Destination {API}. Only numeric arrays, forecast settings and optional start are sent.")
    if not args.send:
        print("Local check passed. No data sent. Add --send to forecast public data.")
        return
    table, plot = Path(args.out + ".csv"), Path(args.out + ".svg")
    if any(p.exists() or p.is_symlink() for p in (table, plot)):
        raise ValueError("Output already exists. Choose another prefix with --out.")
    if not table.parent.is_dir():
        raise ValueError("Choose an existing directory for --out.")
    result = forecast(body)
    svg = chart(args.targets, body, result)
    origin = datetime.fromisoformat(body["start"]) + len(body["history"][0]) * HOUR if "start" in body else None
    with table.open("x", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["target", "step", "timestamp_utc", *LEVELS])
        for i, target in enumerate(args.targets):
            for j in range(args.horizon):
                timestamp = (origin + j * HOUR).isoformat() + "Z" if origin else ""
                writer.writerow([target, j + 1, timestamp, *(result[k][i][j] for k in LEVELS)])
    with plot.open("x", encoding="utf-8") as f:
        f.write(svg)
    print(f"Saved {table} and {plot}.")


if __name__ == "__main__":
    try:
        main()
    except HTTPError as e:
        sys.exit(f"ZipTime returned HTTP {e.code}. Check data limits or retry later.")
    except (OSError, ValueError, OverflowError, csv.Error) as e:
        sys.exit(f"Forecast stopped. {e}")
