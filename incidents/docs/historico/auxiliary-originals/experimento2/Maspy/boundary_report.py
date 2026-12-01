# -*- coding: utf-8 -*-
"""
boundary_report.py
==================
Turns one or more boundary logs (`boundary_log.jsonl`) into a plain-text report that a
reader who does not know the code can follow: one entry per message that crossed the
ExternalChannel, each in the four steps the boundary performs.

  IN  — a message from outside
    [1] RECEIVED    what reached the ExternalChannel, exactly as it arrived
    [2] INTO MASPY  the Belief/Goal the boundary built from it, and the agent it went to
  OUT — a message from a MASPY agent
    [3] FROM MASPY  what the agent sent, through MASPY's native send()
    [4] SENT        what the ExternalChannel put on the wire, and where it went

It reads the same JSONL the channel already writes, and nothing else: the report is a
different way of printing the evidence, not a second instrumentation that could diverge
from it. The events of one message are linked by the channel's crossing id (`I<n>` inbound,
`O<n>` outbound).

The raw payload in [1] and the encoded payload in [4] only exist at the `detailed` level
(`BOUNDARY_LOG_LEVEL=detailed`), which the launchers of both scenarios turn on. On a
`summary` log the report still shows the four steps, from the decoded fields, and says so.

Several logs are merged by time — that is how the MASPY <-> MASPY scenario reads: a message
leaves one system's channel as OUT and arrives at the other's as IN.

Usage:
    python boundary_report.py <boundary_log.jsonl> [more.jsonl ...] [-o report.txt]

Without -o, the report is written next to the first log, as boundary_report.txt.
"""
import argparse
import json
import os
import sys
import textwrap
from datetime import datetime

WIDTH = 100
INDENT = " " * 16

IN_EVENTS = ("raw", "inbound", "delivery", "response")
OUT_EVENTS = ("outbound", "encoded", "reply", "send")


# ----------------------------------------------------------------------
# Reading
# ----------------------------------------------------------------------
def source_labels(paths):
    """A label per log file, used to tell the channels apart.

    Not the channel name: the three systems of experimento3 all call their channel
    `channel`, and crossing ids restart in every channel — grouping by name mixed the
    traffic light's I1 with the fleet's I1. Not the system name either: the intruder
    claims to be `control`, which is the whole point of it. The file is what really
    separates them: log_fleet.jsonl -> "fleet".
    """
    stems = [os.path.splitext(os.path.basename(p))[0] for p in paths]
    stems = [s[4:] if s.startswith("log_") else s for s in stems]
    if len(set(stems)) < len(stems):
        stems = [f"{os.path.basename(os.path.dirname(os.path.abspath(p)))}/{s}"
                 for p, s in zip(paths, stems)]
    return dict(zip(paths, stems))


def read_events(paths):
    """Every event of every log, in time order, each tagged with its source file.
    Unreadable lines are counted, not hidden."""
    labels = source_labels(paths)
    events, broken = [], 0
    for path in paths:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    e = json.loads(line)
                except json.JSONDecodeError:
                    broken += 1
                    continue
                e["_source"] = labels[path] if len(paths) > 1 else e.get("channel", "?")
                events.append(e)
    events.sort(key=lambda e: e.get("ts", ""))
    return events, broken


def local_time(ts, with_date=False):
    try:
        t = datetime.fromisoformat(ts).astimezone()
    except (TypeError, ValueError):
        return str(ts)
    return t.strftime("%Y-%m-%d %H:%M:%S" if with_date else "%H:%M:%S.") + \
        ("" if with_date else f"{t.microsecond // 1000:03d}")


# ----------------------------------------------------------------------
# Formatting helpers
# ----------------------------------------------------------------------
def as_json(value):
    return json.dumps(value, ensure_ascii=False, default=str)


def structure(name, values):
    """`ticket_confirmed("INC-0001", "authorized")` — MASPY stores a one-value belief as the
    bare value, not as a one-element tuple, so both shapes are accepted."""
    if isinstance(values, (list, tuple)):
        args = ", ".join(as_json(v) for v in values)
    else:
        args = as_json(values)
    return f"{name}({args})"


def block(text):
    """A long value wrapped under the step label, so the report stays readable in Notepad."""
    lines = textwrap.wrap(str(text), width=WIDTH - len(INDENT),
                          break_long_words=True, break_on_hyphens=False) or [""]
    return "\n".join(INDENT + line for line in lines)


def step(label, first_line, *more):
    out = [f"{label:<16}{first_line}"]
    for m in more:
        if m:
            out.append(m if m.startswith(INDENT) else INDENT + m)
    return "\n".join(out)


# ----------------------------------------------------------------------
# One entry per crossing
# ----------------------------------------------------------------------
def entry_in(ev, channel_label):
    raw = ev.get("raw")
    inb = ev.get("inbound")
    dlv = ev.get("delivery")
    rsp = ev.get("response")
    dsc = ev.get("discard")
    route = (raw or inb or rsp or {}).get("route", "?")
    sender = (inb or {}).get("sender")
    if not sender and raw is not None and isinstance(raw.get("payload"), dict):
        sender = raw["payload"].get("sender")

    lines = []
    # [1] what arrived
    if raw is not None:
        lines.append(step("[1] RECEIVED", f"POST {route}" + (f"   from {sender}" if sender else ""),
                          block(as_json(raw.get("payload")))))
    elif inb is not None:
        lines.append(step("[1] RECEIVED", f"POST {route}   from {inb.get('sender')}",
                          f"(raw payload not recorded at the summary level) "
                          f"performative {inb.get('performative') or '-'}"))
    else:
        lines.append(step("[1] RECEIVED", f"POST {route}"))

    # [2] what went into MASPY — or why nothing did
    if inb is not None:
        details = [f"profile {inb.get('profile') or '-'}",
                   f"source {inb.get('sender')} ({inb.get('provenance')})"]
        if inb.get("key"):
            details.append(f"key {inb.get('key')}")
        second = [block(" · ".join(details))]
        if dlv is not None:
            second.append(f"delivered to agent {dlv.get('agent')} "
                          f"after {dlv.get('latency_ms', 0):.2f} ms in the channel's queue")
        else:
            second.append("NOT delivered to any agent")
        lines.append(step("[2] INTO MASPY",
                          f"{inb.get('structure', 'Belief')} "
                          f"{structure(inb.get('name'), inb.get('values'))}", *second))
    elif dsc is not None:
        lines.append(step("[2] INTO MASPY", "NOTHING — refused at the boundary",
                          block(f"reason: {dsc.get('reason')}"
                                + (f" ({dsc.get('detail')})" if dsc.get("detail") else ""))))
    if dsc is not None and inb is not None:
        lines.append(INDENT + f"then discarded: {dsc.get('reason')} {dsc.get('detail') or ''}".rstrip())
    if rsp is not None:
        lines.append(step("    answer", f"HTTP {rsp.get('status')} to the sender",
                          block(as_json(rsp.get("body")))))
    return "IN ", lines


def entry_out(ev, channel_label):
    out = ev.get("outbound")
    enc = ev.get("encoded")
    rep = ev.get("reply")
    snd = ev.get("send")
    dsc = ev.get("discard")

    lines = []
    # [3] what the agent sent
    if out is not None:
        lines.append(step("[3] FROM MASPY",
                          f"{out.get('sender')} -> {out.get('destination')}   "
                          f"send({out.get('act')}, {out.get('structure', 'Belief')})",
                          block(structure(out.get("name"), out.get("values")))))
    # [4] what the channel put on the wire, and where
    url = (enc or snd or out or {}).get("url", "?")
    if enc is not None:
        lines.append(step("[4] SENT",
                          f"{enc.get('profile')} via {enc.get('transport')} -> {url}",
                          block(as_json(enc.get("payload")))))
    elif out is not None:
        # No performative here: the profile may still change it on the wire (jacamo-rest
        # sends `inform` as `tell`), and only the detailed level records what really left.
        lines.append(step("[4] SENT", f"{out.get('profile') or '-'} -> {url}",
                          "(encoded payload not recorded at the summary level)"))
    if dsc is not None:
        lines.append(step("    refused", f"{dsc.get('reason')}",
                          block(dsc.get("detail") or "")))
    if rep is not None:
        lines.append(step("    answer", f"HTTP {rep.get('status')} from the destination",
                          block(as_json(rep.get("body")))))
    if snd is not None:
        lines.append(step("    result", f"{snd.get('outcome')}"
                          + (f" — {snd.get('detail')}" if snd.get("detail") else "")))
    return "OUT", lines


# ----------------------------------------------------------------------
# The report
# ----------------------------------------------------------------------
def build(paths, base=None):
    events, broken = read_events(paths)
    channels = sorted({e["_source"] for e in events})
    many = len(channels) > 1

    # Group by (source, crossing); crossing ids restart in every channel.
    crossings, order, loose = {}, [], []
    config = {}
    for e in events:
        d = e.get("direction")
        if d == "lifecycle":
            config.setdefault(e["_source"], []).append(e)
            continue
        c = e.get("crossing")
        if not c:
            loose.append(e)
            continue
        key = (e["_source"], c)
        if key not in crossings:
            crossings[key] = {"ts": e.get("ts", "")}
            order.append(key)
        # One event per kind per crossing; a second one of the same kind is kept apart.
        slot = d if d not in crossings[key] else f"{d}+"
        crossings[key][slot] = e

    items = [("crossing", crossings[k]["ts"], k) for k in order] + \
            [("loose", e.get("ts", ""), e) for e in loose]
    items.sort(key=lambda i: i[1])

    n_in = sum(1 for k in order if k[1].startswith("I"))
    n_out = sum(1 for k in order if k[1].startswith("O"))
    n_delivered = sum(1 for k in order if "delivery" in crossings[k])
    sends = [crossings[k].get("send") for k in order if crossings[k].get("send")]
    n_fail = sum(1 for s in sends if "fail" in str(s.get("outcome", "")).lower()
                 or not str(s.get("outcome", "")).upper().startswith("HTTP 2"))
    n_refused = sum(1 for e in events if e.get("direction") == "discard")
    detailed = any(e.get("direction") in ("raw", "encoded") for e in events)

    out = []
    rule = "=" * WIDTH
    out += [rule, "EXTERNALCHANNEL — BOUNDARY REPORT", rule]
    out.append(f"Generated  : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    # Relative to the report's folder: a report kept as evidence should not carry the path of
    # the machine that produced it.
    shown = [os.path.relpath(p, base) if base else os.path.abspath(p) for p in paths]
    out.append("Logs       : " + ("\n" + " " * 13).join(shown))
    out.append(f"Level      : {'detailed' if detailed else 'summary (no raw or encoded payloads)'}")
    if events:
        out.append(f"Run        : {local_time(events[0].get('ts'), True)} -> "
                   f"{local_time(events[-1].get('ts'), True)} (local time)")
    out.append(f"Channels   : {', '.join(channels)}")
    out.append("")
    out.append(f"Messages in : {n_in:4}  ({n_delivered} delivered to an agent)")
    out.append(f"Messages out: {n_out:4}  ({len(sends) - n_fail} answered 2xx, "
               f"{n_fail} failed or refused by the destination)")
    out.append(f"Refused at the boundary: {n_refused}")
    if broken:
        out.append(f"Unreadable log lines: {broken}")
    out.append("")
    out.append("How to read each entry")
    out.append("  IN  — a message from outside")
    out.append("    [1] RECEIVED    what reached the ExternalChannel, exactly as it arrived")
    out.append("    [2] INTO MASPY  the Belief/Goal the boundary built from it, and the agent it went to")
    out.append("  OUT — a message from a MASPY agent")
    out.append("    [3] FROM MASPY  what the agent sent, through MASPY's native send()")
    out.append("    [4] SENT        what the ExternalChannel put on the wire, and where it went")
    out.append("  The agent's code only ever sees [2] and writes [3]; [1] and [4] exist only at the")
    out.append("  boundary.")

    # The channel's configuration (detailed level): the routes and destinations it had.
    for ch, evs in config.items():
        routes = [e for e in evs if e.get("event") == "route"]
        dests = [e for e in evs if e.get("event") == "destination"]
        if not routes and not dests:
            continue
        out += ["", "-" * WIDTH, f"CONFIGURATION of {ch}"]
        for r in routes:
            out.append(f"  route        POST {r.get('route')} -> {r.get('structure')} "
                       f"{r.get('name')} for agent {r.get('target')}")
        for d in dests:
            out.append(f"  destination  {d.get('destination')} -> {d.get('url')} "
                       f"[{d.get('profile')}]")

    out += ["", "-" * WIDTH, "MESSAGES, in time order", "-" * WIDTH]
    for n, (kind, ts, obj) in enumerate(items, 1):
        if kind == "loose":
            e = obj
            d = e.get("direction")
            head = f"#{n:<4} {'!':<3} {'':<5} {local_time(ts)}"
            if many:
                head += f"   [{e['_source']}]"
            out.append(head)
            if d == "discard":
                out.append(step("    refused", f"{e.get('where')}: {e.get('reason')}",
                                block(e.get("detail") or "")))
            elif d == "deadline_expired":
                out.append(step("    deadline", f"{e.get('destination')} did not reply in time",
                                block(f"key {e.get('key')} · {e.get('url')}")))
            elif d == "deadline_ignored":
                out.append(step("    deadline", f"{e.get('destination')}: deadline ignored "
                                f"({e.get('reason')})", block(e.get("url") or "")))
            elif d == "deadline_abandoned":
                out.append(step("    deadline", f"{e.get('destination')}: wait abandoned, "
                                f"channel stopped",
                                block(f"key {e.get('key')} · {e.get('url')}")))
            else:
                out.append(step(f"    {d}", block(as_json(e)).strip()))
            out.append("")
            continue
        ch, crossing = obj
        ev = crossings[obj]
        direction, lines = (entry_in if crossing.startswith("I") else entry_out)(ev, ch)
        head = f"#{n:<4} {direction} {crossing:<5} {local_time(ts)}"
        if many:
            head += f"   [{ch}]"
        out.append(head)
        out += lines
        out.append("")
    return "\n".join(out) + "\n"


def write_report(paths, out_path=None):
    """Writes the report and returns its path. Used by the launchers of both scenarios."""
    paths = [p for p in paths if os.path.isfile(p)]
    if not paths:
        raise FileNotFoundError("no boundary log found")
    out_path = out_path or os.path.join(os.path.dirname(os.path.abspath(paths[0])),
                                        "boundary_report.txt")
    # UTF-8 with BOM, so that Notepad on any Windows shows the accents right.
    with open(out_path, "w", encoding="utf-8-sig", newline="\r\n") as fh:
        fh.write(build(paths, base=os.path.dirname(os.path.abspath(out_path))))
    return out_path


def main():
    ap = argparse.ArgumentParser(description="Plain-text report of the boundary logs.")
    ap.add_argument("logs", nargs="+", help="boundary_log.jsonl file(s)")
    ap.add_argument("-o", "--output", help="report file (default: boundary_report.txt "
                                           "next to the first log)")
    args = ap.parse_args()
    try:
        path = write_report(args.logs, args.output)
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}: {', '.join(args.logs)}")
        sys.exit(1)
    print(f"Boundary report: {path}")


if __name__ == "__main__":
    main()
