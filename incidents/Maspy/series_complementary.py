# -*- coding: utf-8 -*-
"""
series_complementary.py
=======================
Complementary analysis of the series of ten full runs, made AFTER the series.

It is NOT part of the registered protocol (docs/series-protocol.md) and changes none of its
results. The registered rule (section 5.3) links each delivery to the start of a plan by agent,
name, values and timestamps. This program reads the same archived records and answers two
questions the rule leaves open:

  1. candidates - how many plan starts satisfy the registered rule for each delivery? With
                  exactly one, the link does not depend on the order in which starts are matched.
  2. source     - is the source the plan received equal to the origin recorded at the entry
                  (the declared sender or, when the route sets it, the route's source)?

The set of runs is checked too: the runs found must be exactly the ones of the registered
analysis (analysis/runs.json), each with the same number of deliveries. A missing run, an extra
run, a different total or a missing runs.json fails the analysis.

An equal source shows that the origin reached the plan unchanged. It does not show that the
origin is authentic: the provenance level of each entry is reported next to it.

    python series_complementary.py                       the series archived in this repository
    python series_complementary.py <series folder>       another series, with its analysis/runs.json
    python series_complementary.py --self-test           also alters copies of the records in
                                                         memory and checks that each is detected
    python series_complementary.py --csv <file>          also writes one line per delivery

It writes nothing in the series folder. Exit code: 0 when the set of runs is complete and every
delivery has exactly one candidate and an equal source (and, with --self-test, every alteration
is detected); 1 otherwise.
"""
import argparse
import copy
import csv
import glob
import hashlib
import json
import os
import sys
from collections import Counter

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
# SHA-256 of series_analysis.py in docs/REGISTRO.md: the functions reused are the registered ones.
REGISTERED = "ea1d87a0f882593ce5729f5996c9b92fcfe0f1656ff609e0f7f106e1d842d2b5"
PLATFORM = [("/call", "operator"), ("/jacamo/", "JaCaMo"), ("/spade/", "SPADE"), ("/jade/", "JADE")]


def analyse(log, trace, sa):
    """One row per delivery of an inbound message."""
    inbound = {e["crossing"]: e for e in log if e.get("direction") == "inbound"}
    deliveries = sorted((e for e in log if e.get("direction") == "delivery"
                         and e.get("crossing") in inbound), key=sa.ts)
    plans = [p for p in trace if p.get("kind") == "plan"]

    def same(x, d):
        return (x.get("agent") == d.get("agent") and x.get("name") == d.get("name")
                and sa.same_values(x.get("values"), d.get("values")))

    rows = []
    for n, d in enumerate(deliveries):
        entry = inbound[d["crossing"]]
        following = next((x for x in deliveries[n + 1:] if same(x, d)), None)
        # Starts already matched to another delivery are NOT set aside here: counting them is
        # what shows whether the link is unique.
        found = [p for p in plans if same(p, d) and sa.ts(p) >= sa.ts(d)
                 and (following is None or sa.ts(p) < sa.ts(following))]
        route = str(entry.get("route", ""))
        origin = entry.get("sender")
        source = found[0].get("source") if len(found) == 1 else None
        rows.append({
            "crossing": d["crossing"], "route": route,
            "platform": next((p for r, p in PLATFORM if route.startswith(r)), "other"),
            "provenance": entry.get("provenance"), "candidates": len(found),
            "plan": found[0].get("plan") if len(found) == 1 else None,
            "origin": origin, "source": source,
            # A missing origin or source is never counted as equal.
            "equal": bool(origin) and origin == source})
    return rows


def met(rows):
    return bool(rows) and all(r["candidates"] == 1 and r["equal"] for r in rows)


def load_registered(series):
    """Deliveries of each run in the registered analysis, or None when it cannot be read."""
    path = os.path.join(series, "analysis", "runs.json")
    try:
        with open(path, encoding="utf-8") as fh:
            return {r["folder"]: r["link"]["met"] + r["link"]["not_met"]
                    + r["link"]["not_verifiable"] for r in json.load(fh)}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def completeness(rows_of, registered):
    """Differences between the runs found and the registered ones. Empty when they match."""
    if not registered:
        return ["analysis/runs.json missing, unreadable or empty: the set of runs cannot be checked"]
    problems = [f"{n}: registered, but not found" for n in sorted(set(registered) - set(rows_of))]
    problems += [f"{n}: found, but not registered" for n in sorted(set(rows_of) - set(registered))]
    problems += [f"{n}: {len(rows_of[n])} deliveries, {registered[n]} registered"
                 for n in sorted(set(rows_of) & set(registered)) if len(rows_of[n]) != registered[n]]
    total, expected = sum(map(len, rows_of.values())), sum(registered.values())
    if total != expected:
        problems.append(f"total: {total} deliveries, {expected} registered")
    return problems


def approved(rows_of, registered):
    return not completeness(rows_of, registered) and all(met(r) for r in rows_of.values())


def self_test(log, trace, sa, rows_of, registered):
    """Alters copies of the records of one run, and of the set of runs. Each alteration must be
    detected."""
    rows = analyse(log, trace, sa)
    first = next(r for r in rows if r["candidates"] == 1)
    entry = next(i for i, e in enumerate(log)
                 if e.get("crossing") == first["crossing"] and e.get("direction") == "inbound")
    delivery = next(e for e in log
                    if e.get("crossing") == first["crossing"] and e.get("direction") == "delivery")
    start = next(i for i, p in enumerate(trace) if p.get("kind") == "plan"
                 and p.get("plan") == first["plan"] and p.get("agent") == delivery.get("agent")
                 and p.get("name") == delivery.get("name")
                 and sa.same_values(p.get("values"), delivery.get("values"))
                 and sa.ts(p) >= sa.ts(delivery))

    def changed(where, action):
        l, t = copy.deepcopy(log), copy.deepcopy(trace)
        action(l if where == "log" else t)
        return analyse(l, t, sa)

    cases = [
        ("source changed in the plan trace",
         changed("trace", lambda t: t[start].update(source="other@system"))),
        ("source missing in the plan trace",
         changed("trace", lambda t: t[start].update(source=None))),
        ("origin changed in the boundary log",
         changed("log", lambda l: l[entry].update(sender="other@system"))),
        ("plan start removed", changed("trace", lambda t: t.pop(start))),
        ("plan start duplicated", changed("trace", lambda t: t.append(copy.deepcopy(t[start])))),
        ("values changed in the plan trace",
         changed("trace", lambda t: t[start].update(values=["altered"]))),
    ]
    found = [(name, not met(r)) for name, r in cases]

    last = sorted(rows_of)[-1]
    without = {n: r for n, r in rows_of.items() if n != last}
    sets = [
        ("one run missing", without, registered),
        ("one run added", {**rows_of, "run-extra": rows_of[last]}, registered),
        ("one run replaced by another", {**without, "run-extra": rows_of[last]}, registered),
        ("one delivery missing in a run", {**rows_of, last: rows_of[last][:-1]}, registered),
        ("runs.json missing", rows_of, None),
    ]
    return found + [(name, not approved(r, reg)) for name, r, reg in sets]


def main():
    ap = argparse.ArgumentParser(description="Complementary analysis of the series of ten runs.")
    ap.add_argument("series", nargs="?",
                    default=os.path.join(HERE, "..", "docs", "evidence", "series-20261113"))
    ap.add_argument("--analysis-dir", default=HERE, help="folder of series_analysis.py")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--csv")
    args = ap.parse_args()

    program = os.path.join(args.analysis_dir, "series_analysis.py")
    with open(program, "rb") as fh:
        digest = hashlib.sha256(fh.read()).hexdigest()
    if digest != REGISTERED:
        print(f"series_analysis.py is not the registered file (SHA-256 {digest})")
        return 1
    sys.path.insert(0, os.path.abspath(args.analysis_dir))
    import series_analysis as sa

    print("Complementary analysis, made after the series; not part of the registered protocol.")
    print("series_analysis.py: registered SHA-256 confirmed\n")
    folders = sorted(glob.glob(os.path.join(args.series, "run-*", "")))
    if not folders:
        print(f"no run-* folder in {args.series}")
        return 1

    registered = load_registered(args.series)
    rows_of, records = {}, None
    print(f"{'run':8}{'deliveries':>11}{'registered':>12}{'one candidate':>15}{'equal source':>14}")
    for folder in folders:
        name = os.path.basename(os.path.dirname(folder))
        log = sa.load_jsonl(os.path.join(folder, "boundary_log.jsonl")) or []
        trace = sa.load_jsonl(os.path.join(folder, "plan_trace.jsonl")) or []
        rows = rows_of[name] = analyse(log, trace, sa)
        if met(rows):
            records = records or (log, trace)
        print(f"{name:8}{len(rows):>11}{str((registered or {}).get(name, '-')):>12}"
              f"{sum(r['candidates'] == 1 for r in rows):>15}{sum(r['equal'] for r in rows):>14}")

    everything = [{"run": n, **r} for n, rows in rows_of.items() for r in rows]
    print(f"{'total':8}{len(everything):>11}{(sum(registered.values()) if registered else '-'):>12}"
          f"{sum(r['candidates'] == 1 for r in everything):>15}{sum(r['equal'] for r in everything):>14}")
    problems = completeness(rows_of, registered)
    print(f"\nSet of runs: {len(rows_of)} found, {len(registered or {})} registered;",
          "complete" if not problems else "NOT COMPLETE")
    for problem in problems:
        print("  NOT MET", problem)
    ok = approved(rows_of, registered)
    print("\nBy platform and provenance level (deliveries, equal source):")
    count = Counter((r["platform"], r["provenance"]) for r in everything)
    equal = Counter((r["platform"], r["provenance"]) for r in everything if r["equal"])
    for k in sorted(count, key=str):
        print(f"  {k[0]:10}{str(k[1]):26}{count[k]:>5}{equal[k]:>6}")
    for r in everything:
        if r["candidates"] != 1 or not r["equal"]:
            print("  NOT MET", r)

    if args.csv and everything:
        with open(args.csv, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(everything[0]))
            w.writeheader()
            w.writerows(everything)
    if args.self_test:
        print("\nSelf-test (records altered in memory):")
        if not records:
            print("  not run: no run meets the analysis")
            ok = False
        else:
            for case, detected in self_test(*records, sa, rows_of, registered):
                print(f"  {'detected' if detected else 'NOT DETECTED':14}{case}")
                ok = ok and detected
    print("\nResult:", "the set is complete and every delivery has one candidate and an equal source" if ok else "NOT MET")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
