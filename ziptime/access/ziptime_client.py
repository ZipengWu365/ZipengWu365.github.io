#!/usr/bin/env python3
"""Zip-5M v0.1 hourly CSV client. Python 3.9+, standard library only.

Run without --send to check the file locally. Add --send for hosted inference
on public data. No model download, account or API key is needed.

Input selection guide: https://zipengwu.me/ziptime/access/#tips
Code agent prompt: https://zipengwu.me/ziptime/access/code-agent-prompt.txt
"""
import argparse
import csv
import hashlib
import os
import secrets
import tempfile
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
    p.add_argument("--mode", choices=("standard", "fast", "adaptive"), default="standard", help="standard (default), fast for latency, adaptive for within-history adjustment")
    p.add_argument("--state", type=Path, help="local state file for optional rolling interval calibration. Use one per series group")
    p.add_argument("--compare", type=int, choices=range(1, 13), metavar="K", help="score standard and fast at K past cutoffs (1–12) instead of forecasting")
    p.add_argument("--include-adaptive", action="store_true", help="include adaptive in --compare (three calls per cutoff instead of two)")
    p.add_argument("--score-from", type=int, default=1, help="first forecast step to score with --compare (1-based)")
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
    if getattr(args, "compare", None):
        step = h-args.score_from+1
        if not 1 <= step <= h:
            raise ValueError("Choose --score-from within the forecast horizon.")
        extra = h + (args.compare-1)*step
        count = min(8192, n-extra) if args.history is None else args.history
        if count < 1 or count+extra > n:
            raise ValueError("Need observed rows for history, gap and all held-out hours.")
        count += extra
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
    if getattr(args, "mode", "standard") != "standard":
        body["mode"] = args.mode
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
    if getattr(args, "compare", None):
        return body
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
    if "calibration" in body:
        state = result.get("calibration")
        if (not isinstance(state, dict) or not isinstance(state.get("token"), str)
                or type(state.get("settled")) is not int or not isinstance(state.get("adjusted"), list)
                or len(state["adjusted"]) != m or any(type(x) is not bool for x in state["adjusted"])):
            raise ValueError("Missing or invalid calibration reply. State unchanged.")
    return result


def compare(args, data):
    """Use equal rolling contexts. Only observed values at the cutoff enter each request."""
    if args.state or args.mode != "standard" or args.known or "start" not in data:
        raise ValueError("For --compare use --time or --start, targets and optional --past. Omit --known, --state and --mode.")
    h, skip = args.horizon, args.score_from - 1
    if not 0 <= skip < h:
        raise ValueError("Use --score-from between 1 and the horizon.")
    stride = h - skip
    n = len(data["history"][0]) - h - (args.compare-1)*stride
    if n < 1:
        raise ValueError("Allow more observed history for the requested windows.")
    start = datetime.fromisoformat(data["start"])
    print(f"Compare {args.compare} windows with {n} history hours per call, scoring steps {skip+1}–{h}.")
    names = ["standard", "fast"]
    if args.include_adaptive:
        names.append("adaptive")
    print(f"Planned calls: {len(names)*args.compare}. Each excludes its own withheld targets. Earlier outcomes may enter later histories.")
    if not args.send:
        print("Local check passed. No data sent. Add --send to compare on public data.")
        return
    if n >= 168 or (h <= 168 and n+skip >= 168):
        names.append("week")
    else:
        print("Weekly baseline unavailable. Include at least 168 hours before the first scored hour.")
    sums = {k: [0.] * len(args.targets) for k in names}
    counts = {k: [0] * len(args.targets) for k in names}
    for i in range(args.compare):
        a = i*stride
        b = a+n
        payload = dict(history=[x[a:b] for x in data["history"]], horizon=h, quantiles="all",
                       start=(start+a*HOUR).isoformat())
        if args.past:
            payload["past_covariates"] = [x[a:b] for x in data["past_covariates"]]
        for mode in names:
            values = forecast(dict(payload, mode=mode)) if mode != "week" else None
            for j, x in enumerate(data["history"]):
                for t in range(skip, h):
                    # Repeat the last available week when a horizon exceeds 168 hours.
                    pred = values["p50"][j][t] if values else x[b+t-168*(t//168+1)]
                    sums[mode][j] += abs(x[b+t]-pred)
                    if values and values["p10"][j][t] <= x[b+t] <= values["p90"][j][t]:
                        counts[mode][j] += 1
    total = stride*args.compare
    for j, name in enumerate(args.targets):
        print(f"{name} | {total} scored hours | Lower MAE is better")
        for mode in names:
            coverage = f"  P10–P90 coverage {counts[mode][j]/total:.1%}" if mode != "week" else ""
            print(f"  {mode:8} MAE {sums[mode][j]/total:.6g}{coverage}")
    print("These scores describe the chosen windows. Check on later dates before choosing a mode.")


def state_options(args, body):
    path = args.state
    if not path:
        return
    if "start" not in body or args.horizon < 2 or args.horizon*len(args.targets) > 1344:
        raise ValueError("Use --time or --start, at least 2 forecast hours and up to 1344 target-hours with --state.")
    if path.is_symlink() or not path.parent.is_dir() or path.resolve() in (
        args.csv.resolve(), Path(args.out+".csv").resolve(), Path(args.out+".svg").resolve()
    ):
        raise ValueError("Choose a separate local state file in an existing folder.")
    shape = [args.targets, args.past, args.known, args.horizon, args.mode]
    schema = hashlib.sha256(json.dumps(shape, ensure_ascii=True).encode()).hexdigest()
    args.state_schema = schema
    args.previous = None
    if path.exists():
        if not path.is_file() or path.stat().st_size > 1650000:
            raise ValueError("Expected a small ZipTime state file.")
        args.previous = path.read_bytes()
        previous = json.loads(args.previous)
        if (not isinstance(previous, dict) or previous.get("schema") != schema
                or previous.get("format") != "ziptime-interval-v1"
                or not isinstance(previous.get("stream"), str) or not isinstance(previous.get("cutoff"), str)
                or not re.fullmatch("[a-f0-9]{32}", previous["stream"])
                or not isinstance(previous.get("token"), str)
                or not re.fullmatch("[a-zA-Z0-9+/]{38,1600000}={0,2}", previous["token"])):
            raise ValueError("Invalid state or changed series, mode or horizon. Choose another state file.")
        if body_origin(body) <= utc(previous.get("cutoff", ""), "state"):
            raise ValueError("The data must advance beyond the previous forecast cutoff.")
        body["calibration"] = {k:previous[k] for k in ("stream", "token")}
    else:
        body["calibration"] = {"stream": secrets.token_hex(16)}
    print("Interval calibration enabled. A random stream ID and any encrypted state are included with --send.")


def body_origin(body):
    return datetime.fromisoformat(body["start"]) + len(body["history"][0])*HOUR


def save_state(args, body, state):
    path = args.state
    output = dict(format="ziptime-interval-v1", schema=args.state_schema, cutoff=body_origin(body).isoformat(),
                  stream=body["calibration"]["stream"], token=state["token"])
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as f:
        tmp = Path(f.name)
        json.dump(output, f)
    try:
        if args.previous is None:
            os.link(tmp, path)
        elif path.is_symlink() or path.read_bytes() != args.previous:
            raise ValueError("State changed during this forecast. Use one process per stream.")
        else:
            os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    changed = [name for name, flag in zip(args.targets, state["adjusted"]) if flag]
    print(f"Saved {path}. Completed windows retained: {state['settled']}. Adjusted intervals: {changed}. P50 unchanged.")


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
    print(f"Destination {API}. Sends selected numeric values, settings and optional start time with --send.")
    if args.compare:
        return compare(args, body)
    if args.include_adaptive:
        raise ValueError("--include-adaptive requires --compare.")
    if args.score_from != 1:
        raise ValueError("--score-from requires --compare.")
    print("Mode", args.mode)
    state_options(args, body)
    if len(json.dumps(body, allow_nan=False, separators=(",", ":")).encode()) > 4 * 1024 * 1024:
        raise ValueError("Request exceeds 4 MiB. Reduce history or column count.")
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
    if args.state:
        save_state(args, body, result["calibration"])


if __name__ == "__main__":
    try:
        main()
    except HTTPError as e:
        if e.code == 400:
            try:
                hint = json.loads(e.read(1024)).get("error", "")
                if isinstance(hint, str) and hint and hint.isprintable():
                    sys.exit(f"ZipTime rejected this request. {hint}")
            except (ValueError, OSError, AttributeError):
                pass
        sys.exit(f"ZipTime returned HTTP {e.code}. Check data limits or retry later.")
    except (OSError, ValueError, OverflowError, csv.Error) as e:
        sys.exit(f"Forecast stopped. {e}")
