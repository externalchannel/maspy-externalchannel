# -*- coding: utf-8 -*-
"""
series_analysis.py
==================
Analysis of the series of ten full runs (docs/series-protocol.md, sections 5 and 8).

It reads ONLY the archived run folders (boundary_log.jsonl, plan_trace.jsonl, driver.json,
run.json and the platforms' outputs) and recomputes everything from them: nothing is typed
by hand, so that every value in the dissertation can be recomputed from the data that
produced it.

    python series_analysis.py <series folder> [--out <folder>]
    python series_analysis.py ../docs/evidence/series-pilot --out ../docs/evidence/series-pilot/analysis

A series folder holds one subfolder per attempt (run-01, run-02, ... or pilot-1, ...), each
with a run.json. Output (in --out, default <series folder>/analysis):

  summary.txt            the per-run criteria and the descriptive tables, readable
  table13.csv            the rows of the dissertation's Table 13
  runs.json              everything computed, per run (for checking)
  incidents.csv          per text x run: classification, model, plan, who handled, times
  llm_stability.csv      per text: urgency and is_incident in each run
  crossings.pdf/.png     Figure fig:serie-travessias
  queue.pdf/.png         Figure fig:serie-fila

The minimum integration criteria (section 5):
  coverage  - seven cells, platform x direction, at least one crossing in the window;
  treatment - every message received in the window refused, delivered or discarded with a
              record by end mark + grace; zero without outcome;
  link      - every delivery matched to the start of a plan with the same agent, trigger
              name and values, at or after the delivery: met / not met / not verifiable.
"""
import argparse
import csv
import json
import os
import re
import statistics
import sys
from datetime import datetime, timedelta

CHANNEL = "coordinator_channel"

COVERAGE = [
    ("operator -> MASPY", "in", lambda e: e.get("route") == "/call"),
    ("MASPY -> JaCaMo", "out", lambda e: e.get("destination") == "work_order_system"),
    ("JaCaMo -> MASPY", "in", lambda e: e.get("route") == "/jacamo/ticket"),
    ("MASPY -> SPADE", "out", lambda e: e.get("destination") == "field_team"),
    ("SPADE -> MASPY", "in", lambda e: str(e.get("route", "")).startswith("/spade/")
     and e.get("route") != "/spade/available"),
    ("MASPY -> JADE", "out", lambda e: e.get("destination") == "jade_provider"),
    ("JADE -> MASPY", "in", lambda e: str(e.get("route", "")).startswith("/jade/")),
]

PLATFORM_OF_ROUTE = [("/call", "operator"), ("/jacamo/", "JaCaMo"), ("/spade/", "SPADE"),
                     ("/jade/", "JADE"), ("/incident", "operator")]
PLATFORM_OF_DEST = {"work_order_system": "JaCaMo", "field_team": "SPADE",
                    "jade_provider": "JADE"}

# Plans that name a path of the incident (protocol, section 8.3).
PATH_PLANS = {
    "plan_a_standby_team": "Plan A",
    "plan_b_high_without_standby": "Plan B high without standby",
    "plan_b_medium_urgency": "Plan B medium",
    "plan_b_low_urgency": "Plan B low",
    "receive_spade_refusal": "refusal + re-deliberation (D5)",
    "receive_denial_no_electrician": "denial, held (D6)",
    "register_incident_for_review": "inconsistent structure (P8)",
    "receive_no_reply": "no reply (D3)",
    "discard_non_incident": "not an incident",
}
FINAL = {"service_completed_spade": "SPADE", "service_completed_jade": "JADE",
         "service_failed_jade": "JADE (failure)"}
ERROR_LINE = re.compile(r"\b(error|exception|traceback)\b", re.IGNORECASE)


def ts(e) -> datetime:
    return datetime.fromisoformat(e["ts"])


def load_jsonl(path):
    if not os.path.isfile(path):
        return None
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return out


def same_values(a, b) -> bool:
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True,
                                                                     default=str)


def key_of_values(values):
    """The incident key inside a structure's values, when there is one."""
    if isinstance(values, list) and values and isinstance(values[0], str) \
            and values[0].startswith("INC-"):
        return values[0]
    return None


# ------------------------------------------------------------------------------------------
def analyse_run(folder: str) -> dict:
    run = json.load(open(os.path.join(folder, "run.json"), encoding="utf-8"))
    driver = {}
    if os.path.isfile(os.path.join(folder, "driver.json")):
        driver = json.load(open(os.path.join(folder, "driver.json"), encoding="utf-8"))
    log = [e for e in (load_jsonl(os.path.join(folder, "boundary_log.jsonl")) or [])
           if e.get("channel") in (CHANNEL, None)]
    trace = load_jsonl(os.path.join(folder, "plan_trace.jsonl"))
    end_mark = run.get("end_mark") or driver.get("end_mark")
    end = datetime.fromisoformat(end_mark) if end_mark else max(ts(e) for e in log)
    grace = end + timedelta(seconds=driver.get("grace_s", 5))
    R = {"folder": os.path.basename(folder), "attempt": run.get("attempt"),
         "pilot": run.get("pilot"), "started_local": run.get("started_local"),
         "git_head": run.get("git_head"), "git_dirty": bool(run.get("git_dirty")),
         "channel_sha256": run.get("channel_sha256"), "prompt_sha256": run.get("prompt_sha256"),
         "end_mark": end_mark}

    by_crossing = {}
    for e in log:
        c = e.get("crossing")
        if c:
            by_crossing.setdefault(c, []).append(e)

    # --- coverage --------------------------------------------------------------------------
    in_window = [e for e in log if ts(e) <= end]
    cov = {}
    for cell, kind, pred in COVERAGE:
        direction = "inbound" if kind == "in" else "outbound"
        cov[cell] = sum(1 for e in in_window if e.get("direction") == direction and pred(e))
    R["coverage"] = cov
    R["coverage_ok"] = sum(1 for v in cov.values() if v > 0)
    R["coverage_missing"] = [c for c, v in cov.items() if v == 0]

    # --- treatment of each message received ------------------------------------------------
    received = sorted({c for c, evs in by_crossing.items()
                       if c.startswith("I") and any(e.get("direction") in ("raw", "inbound")
                                                    and ts(e) <= end for e in evs)},
                      key=lambda c: int(c[1:]))
    t = {"received": len(received), "refused": 0, "delivered": 0, "discarded": 0,
         "without_outcome": 0, "without_outcome_list": [], "refusal_reasons": {}}
    for c in received:
        evs = [e for e in by_crossing[c] if ts(e) <= grace]
        resp = [e for e in evs if e.get("direction") == "response"]
        status = resp[0].get("status") if resp else None
        delivered = any(e.get("direction") == "delivery" for e in evs)
        discards = [e for e in evs if e.get("direction") == "discard"]
        if status is not None and int(status) >= 400:
            t["refused"] += 1
            reason = (discards[0].get("reason") if discards else str(status))
            t["refusal_reasons"][reason] = t["refusal_reasons"].get(reason, 0) + 1
        elif delivered:
            t["delivered"] += 1
        elif discards:
            t["discarded"] += 1
        else:
            t["without_outcome"] += 1
            t["without_outcome_list"].append(c)
    R["treatment"] = t

    # --- link message -> structure -> plan -------------------------------------------------
    deliveries = sorted([e for e in log if e.get("direction") == "delivery"
                         and e.get("crossing") in set(received)], key=ts)
    link = {"met": 0, "not_met": 0, "not_verifiable": 0, "not_met_list": [],
            "plan_of": {}}
    plans = [p for p in (trace or []) if p.get("kind") == "plan"]
    used = set()
    for n, d in enumerate(deliveries):
        if not trace:
            link["not_verifiable"] += 1
            continue
        # Protocol 5.3: the plan starts at or after this delivery AND before the next delivery
        # of an identical structure to the same agent (otherwise it may be that one's plan).
        nxt = next((x for x in deliveries[n + 1:]
                    if x.get("agent") == d.get("agent") and x.get("name") == d.get("name")
                    and same_values(x.get("values"), d.get("values"))), None)
        found = None
        for i, p in enumerate(plans):
            if i in used:
                continue
            if (p.get("agent") == d.get("agent") and p.get("name") == d.get("name")
                    and same_values(p.get("values"), d.get("values"))
                    and ts(p) >= ts(d) and (nxt is None or ts(p) < ts(nxt))):
                found = i
                break
        if found is None:
            link["not_met"] += 1
            link["not_met_list"].append(f"{d.get('crossing')} {d.get('name')}")
        else:
            used.add(found)
            link["met"] += 1
            link["plan_of"][d["crossing"]] = plans[found]["plan"]
    R["link"] = link

    # --- crossings per platform and direction (figure) -------------------------------------
    counts = {}
    for e in in_window:
        if e.get("direction") == "inbound":
            plat = next((p for r, p in PLATFORM_OF_ROUTE if str(e.get("route", "")).startswith(r)),
                        "other")
            sub = "announcement" if e.get("route") == "/spade/available" else "reply"
            counts.setdefault(plat, {}).setdefault("in_" + sub, 0)
            counts[plat]["in_" + sub] += 1
        elif e.get("direction") == "outbound":
            plat = PLATFORM_OF_DEST.get(e.get("destination"), "other")
            counts.setdefault(plat, {}).setdefault("out", 0)
            counts[plat]["out"] += 1
    R["crossings"] = counts
    R["announcements"] = counts.get("SPADE", {}).get("in_announcement", 0)

    # --- queue interval (figure) -----------------------------------------------------------
    R["queue_ms"] = [d["latency_ms"] for d in deliveries if "latency_ms" in d]

    # --- sends, deadlines, discards --------------------------------------------------------
    sends = {}
    for e in log:
        if e.get("direction") == "send" and ts(e) <= grace:
            out_ev = next((x for x in by_crossing.get(e.get("crossing"), [])
                           if x.get("direction") == "outbound"), {})
            dest = out_ev.get("destination", e.get("url"))
            outcome = str(e.get("outcome"))
            if outcome == "failure" and e.get("detail"):
                # The team's HTTP 409 is its refusal (D5), reported apart from real failures.
                outcome = f"failure ({e['detail']})"
            sends.setdefault(dest, {}).setdefault(outcome, 0)
            sends[dest][outcome] += 1
    R["sends"] = sends
    other = {}
    for e in log:
        d = e.get("direction")
        if d in ("deadline_expired", "deadline_ignored", "deadline_abandoned", "discard"):
            k = d if d != "discard" else f"discard:{e.get('reason')}"
            other[k] = other.get(k, 0) + 1
    R["boundary_events"] = other

    # --- incidents ------------------------------------------------------------------------
    texts = driver.get("texts", {})
    llm = [x for x in (trace or []) if x.get("kind") == "llm"]
    incidents = []
    for x in llm:
        key = texts.get(x.get("text"))
        inc = {"text": x.get("text"), "key": key if key and key.startswith("INC-") else None,
               "llm_ok": x.get("ok"), "model": x.get("model"),
               "llm_latency_ms": x.get("latency_ms"), "is_incident": x.get("is_incident"),
               "type": x.get("type"), "location": x.get("location"),
               "urgency": x.get("urgency"), "paths": [], "handled_by": None,
               "ticket_to_final_s": None}
        k = inc["key"]
        if k:
            for p in plans:
                v = p.get("values")
                pk = key_of_values(v)
                if pk == k and p.get("plan") in PATH_PLANS:
                    inc["paths"].append(PATH_PLANS[p["plan"]])
            ticket = [e for e in log if e.get("direction") == "outbound"
                      and e.get("name") == "new_ticket" and e.get("key") == k]
            finals = [e for e in log if e.get("direction") == "delivery"
                      and e.get("name") in FINAL and e.get("key") == k]
            if finals:
                inc["handled_by"] = FINAL[finals[0]["name"]]
            if ticket and finals:
                inc["ticket_to_final_s"] = round((ts(finals[0]) - ts(ticket[0])).total_seconds(), 1)
        elif x.get("ok") and x.get("is_incident") is False:
            inc["paths"].append("not an incident")
        incidents.append(inc)
    R["incidents"] = incidents
    R["models"] = sorted({str(x.get("model")) for x in llm if x.get("ok")})
    R["llm_failures"] = sum(1 for x in llm if not x.get("ok"))
    R["plans_exercised"] = sorted({PATH_PLANS[p["plan"]] for p in plans
                                   if p.get("plan") in PATH_PLANS})

    # --- driver timeouts and errors in the outputs ----------------------------------------
    R["driver_timeouts"] = [f"phase {p['phase']}: {w['what']}" for p in driver.get("phases", [])
                            for w in p.get("waits", []) if not w.get("ok")]
    errs = {}
    for name in ("coordinator", "jacamo", "jade", "spade"):
        lines = []
        for suffix in ("", "_err"):
            path = os.path.join(folder, f"{name}{suffix}.txt")
            if os.path.isfile(path):
                with open(path, encoding="utf-8", errors="replace") as fh:
                    lines += [l.rstrip() for l in fh if ERROR_LINE.search(l)]
        errs[name] = {"count": len(lines), "first": lines[:5]}
    R["output_error_lines"] = errs

    # --- classification (rule 2.4 of the protocol) -----------------------------------------
    # Inconclusive when ANY Gemini call failed after every attempt on every model: the
    # script was not carried out as planned (decided after the first pilot, where 9 of 14
    # calls failed and the coverage was still 7/7). A call the driver could not resolve
    # (timeout) is flagged for reading, not classified automatically.
    unresolved = [t for t, v in texts.items() if v == "timeout"]
    if R["llm_failures"]:
        R["classification"] = "inconclusive"
        R["diagnosis"] = (f"{R['llm_failures']} Gemini call(s) failed after every attempt "
                          "(rule 2.4)")
    elif unresolved:
        R["classification"] = "to review"
        R["diagnosis"] = f"call(s) not resolved by the driver: {unresolved}"
    else:
        R["classification"] = "concluded"
        R["diagnosis"] = ""
    # Calls answered by a model other than the one the run fixed (run.json): with a single
    # model and no fallback this should be 0, and is reported, not assumed.
    expected = (run.get("fixed_env") or {}).get("GEMINI_MODEL")
    # A classification declared by the author for a documented environment failure
    # (rule 2.5), in classification.json next to the run, takes precedence. The values above
    # are kept and reported with the attempt.
    declared = os.path.join(folder, "classification.json")
    if os.path.isfile(declared):
        d = json.load(open(declared, encoding="utf-8"))
        R["classification"] = d["classification"]
        R["diagnosis"] = d.get("diagnosis", "")
        R["declared"] = True
    R["model_expected"] = expected
    R["model_switches"] = sum(1 for x in llm if x.get("ok") and expected
                              and x.get("model") != expected)
    R["criteria_met"] = (R["coverage_ok"] == len(COVERAGE) and t["without_outcome"] == 0
                         and link["not_met"] == 0 and link["not_verifiable"] == 0)
    return R


# ------------------------------------------------------------------------------------------
def figures(runs, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import MaxNLocator
    plt.rcParams["font.family"] = "DejaVu Sans"
    # The dissertation's palette: green for the inbound flow, blue for the outbound one.
    IN_FILL, IN_EDGE = "#d5efe0", "#1e7a4c"
    OUT_FILL, OUT_EDGE = "#d4e6f7", "#1f5f9e"
    INK = "#1a1a1a"
    labels = [str(i + 1) for i in range(len(runs))]
    x = list(range(len(runs)))

    fig, axes = plt.subplots(1, 4, figsize=(6.3, 2.5), sharey=False)
    for ax, plat in zip(axes, ("operator", "JaCaMo", "SPADE", "JADE")):
        rep = [r["crossings"].get(plat, {}).get("in_reply", 0) for r in runs]
        ann = [r["crossings"].get(plat, {}).get("in_announcement", 0) for r in runs]
        out_ = [r["crossings"].get(plat, {}).get("out", 0) for r in runs]
        w = 0.38
        ax.bar([i - w / 2 for i in x], rep, w, color=IN_FILL, edgecolor=IN_EDGE, lw=0.8,
               label="recebidas")
        if any(ann):
            ax.bar([i - w / 2 for i in x], ann, w, bottom=rep, color="white", edgecolor=IN_EDGE,
                   hatch="////", lw=0.8, label="avisos de disponibilidade")
        ax.bar([i + w / 2 for i in x], out_, w, color=OUT_FILL, edgecolor=OUT_EDGE, lw=0.8,
               label="enviadas")
        ax.set_title(plat if plat != "operator" else "operador", fontsize=8, color=INK)
        ax.set_xticks(x)
        ax.set_xticklabels(labels, fontsize=6)
        ax.tick_params(axis="y", labelsize=6)
        ax.yaxis.set_major_locator(MaxNLocator(integer=True))
        ax.set_xlabel("execução", fontsize=6)
        ax.spines[["top", "right"]].set_visible(False)
    axes[0].set_ylabel("mensagens", fontsize=7)
    handles, names = [], []
    for ax in axes:
        for h, n in zip(*ax.get_legend_handles_labels()):
            if n not in names:
                handles.append(h)
                names.append(n)
    fig.legend(handles, names, loc="lower center", ncol=3, fontsize=6, frameon=False,
               bbox_to_anchor=(0.5, -0.02))
    fig.tight_layout(rect=(0, 0.06, 1, 1))
    for ext in ("pdf", "png"):
        fig.savefig(os.path.join(out, f"crossings.{ext}"), dpi=300, bbox_inches="tight")
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(6.3, 2.4))
    data = [r["queue_ms"] or [float("nan")] for r in runs]
    ax.boxplot(data, whis=(0, 100), widths=0.5, patch_artist=True,
               boxprops=dict(facecolor=IN_FILL, edgecolor=IN_EDGE, lw=0.8),
               medianprops=dict(color=INK, lw=1.0),
               whiskerprops=dict(color=IN_EDGE, lw=0.8), capprops=dict(color=IN_EDGE, lw=0.8))
    ax.set_xticks([i + 1 for i in x])
    ax.set_xticklabels([f"{l}\nn={len(r['queue_ms'])}" for l, r in zip(labels, runs)],
                       fontsize=6)
    ax.set_xlabel("execução", fontsize=7)
    ax.set_ylabel("ms", fontsize=7)
    ax.tick_params(axis="y", labelsize=6)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    for ext in ("pdf", "png"):
        fig.savefig(os.path.join(out, f"queue.{ext}"), dpi=300, bbox_inches="tight")
    plt.close(fig)


def write_outputs(runs, out):
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "runs.json"), "w", encoding="utf-8") as fh:
        json.dump(runs, fh, ensure_ascii=False, indent=2, default=str)

    with open(os.path.join(out, "table13.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["run", "attempt", "coverage", "refused", "delivered", "discarded",
                    "without_outcome", "link_met", "link_not_met", "link_not_verifiable",
                    "classification"])
        for r in runs:
            t, l = r["treatment"], r["link"]
            w.writerow([r.get("series_run") or "", r["attempt"],
                        f"{r['coverage_ok']}/{len(COVERAGE)}", t["refused"],
                        t["delivered"], t["discarded"], t["without_outcome"], l["met"],
                        l["not_met"], l["not_verifiable"], r["classification"]])

    with open(os.path.join(out, "incidents.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["run", "attempt", "text", "key", "llm_ok", "model", "llm_latency_ms",
                    "is_incident", "type", "urgency", "location", "paths", "handled_by",
                    "ticket_to_final_s"])
        for r in runs:
            for inc in r["incidents"]:
                w.writerow([r.get("series_run") or "", r["attempt"], inc["text"], inc["key"], inc["llm_ok"], inc["model"],
                            inc["llm_latency_ms"], inc["is_incident"], inc["type"],
                            inc["urgency"], inc["location"], " > ".join(inc["paths"]),
                            inc["handled_by"], inc["ticket_to_final_s"]])

    texts = []
    for r in runs:
        for inc in r["incidents"]:
            if inc["text"] not in texts:
                texts.append(inc["text"])
    with open(os.path.join(out, "llm_stability.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        # Every attempt, concluded or not: the classification of each call is informative
        # whatever happened to the rest of the attempt.
        w.writerow(["text"] + [f"attempt {r['attempt']}" for r in runs] + ["agreement"])
        for text in texts:
            cells = []
            for r in runs:
                inc = next((x for x in r["incidents"] if x["text"] == text), None)
                if not inc:
                    cells.append("")
                elif not inc["llm_ok"]:
                    cells.append("LLM failed")
                elif inc["is_incident"] is False:
                    cells.append("not incident")
                else:
                    cells.append(str(inc["urgency"]))
            values = [c for c in cells if c]
            top = max(set(values), key=values.count) if values else ""
            w.writerow([text] + cells + [f"{values.count(top)}/{len(values)} {top}"])

    lines = []
    P = lines.append
    P("SERIES ANALYSIS (docs/series-protocol.md)")
    P("=" * 78)
    for r in runs:
        t, l = r["treatment"], r["link"]
        P(f"\nAttempt {r['attempt']} ({r['folder']}) - series run "
          f"{r.get('series_run') or '-'}, {r['started_local']}"
          f"{'  PILOT' if r['pilot'] else ''}")
        P(f"  code {str(r['git_head'])[:7]}{' (uncommitted changes)' if r['git_dirty'] else ''}"
          f", channel {str(r['channel_sha256'])[:8]}, prompt {str(r['prompt_sha256'])[:8]}")
        P(f"  classification: {r['classification']} {r['diagnosis']}")
        P(f"  minimum criteria met: {r['criteria_met']}")
        P(f"  coverage {r['coverage_ok']}/{len(COVERAGE)}: " +
          ", ".join(f"{c} {v}" for c, v in r["coverage"].items()))
        P(f"  received {t['received']}: refused {t['refused']} {t['refusal_reasons'] or ''}, "
          f"delivered {t['delivered']}, discarded {t['discarded']}, "
          f"without outcome {t['without_outcome']} {t['without_outcome_list'] or ''}")
        P(f"  link: met {l['met']}, not met {l['not_met']} {l['not_met_list'] or ''}, "
          f"not verifiable {l['not_verifiable']}")
        q = r["queue_ms"]
        if q:
            P(f"  queue ms: n={len(q)} median {statistics.median(q):.3f} "
              f"max {max(q):.3f}")
        P(f"  sends: {r['sends']}")
        P(f"  boundary events: {r['boundary_events'] or 'none'}")
        P(f"  models: {r['models']} (fixed: {r['model_expected']}); calls answered by "
          f"another model: {r['model_switches']}; Gemini failures: {r['llm_failures']}")
        P(f"  plans exercised: {r['plans_exercised']}")
        P(f"  driver timeouts: {r['driver_timeouts'] or 'none'}")
        P("  error lines in outputs: " + ", ".join(f"{k} {v['count']}" for k, v in
                                                   r["output_error_lines"].items()))
        P("  incidents:")
        for inc in r["incidents"]:
            P(f"    {str(inc['key'] or '-'):8} {str(inc['urgency'] or '-'):6} "
              f"{' > '.join(inc['paths']) or '-':48} {str(inc['handled_by'] or '-'):6} "
              f"{inc['ticket_to_final_s'] if inc['ticket_to_final_s'] is not None else '-':>6} "
              f"{inc['text'][:40]}")
    with open(os.path.join(out, "summary.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="Analysis of the series of ten runs.")
    ap.add_argument("series")
    ap.add_argument("--out")
    args = ap.parse_args()
    folders = sorted(os.path.join(args.series, d) for d in os.listdir(args.series)
                     if os.path.isfile(os.path.join(args.series, d, "run.json")))
    if not folders:
        print("No run folder (with run.json) found.")
        return 1
    runs = [analyse_run(f) for f in folders]
    # The series is the set of CONCLUDED runs, numbered 1..N in order of execution (the
    # dissertation's "execução"); every attempt keeps its own number and is reported.
    k = 0
    for r in runs:
        if r["classification"] == "concluded":
            k += 1
            r["series_run"] = k
        else:
            r["series_run"] = None
    out = args.out or os.path.join(args.series, "analysis")
    os.makedirs(out, exist_ok=True)
    print(write_outputs(runs, out))
    concluded = [r for r in runs if r["series_run"]]
    figures(concluded or runs, out)
    print(f"\nOutputs in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
