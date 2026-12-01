# -*- coding: utf-8 -*-
"""Extracts the measurements of the incident scenario from a run's boundary log.

Counts crossings per platform and direction, outcomes and queue times, reading only what the
boundary already wrote.

Usage: python measure_c1.py [boundary_log.jsonl]
"""

import json
import os
import statistics
import sys
from datetime import datetime

# Keys and `direction` values of the logs written before the translation.
_LEGACY_KEYS = {
    "direcao": "direction", "travessia": "crossing", "canal": "channel", "rota": "route",
    "remetente": "sender", "perfil": "profile", "performativa": "performative",
    "chave": "key", "proveniencia": "provenance", "estrutura": "structure",
    "nome": "name", "valores": "values", "agente": "agent", "prioridade": "priority",
    "latencia_ms": "latency_ms", "destino": "destination", "linguagem": "language",
    "situacao": "outcome", "detalhe": "detail", "onde": "where", "motivo": "reason",
}
_LEGACY_DIRECTIONS = {
    "entrada": "inbound", "entrega": "delivery", "saida": "outbound", "envio": "send",
    "prazo_esgotado": "deadline_expired", "descarte": "discard",
}


def _normalize(event: dict) -> dict:
    e = {_LEGACY_KEYS.get(k, k): v for k, v in event.items()}
    e["direction"] = _LEGACY_DIRECTIONS.get(e.get("direction"), e.get("direction"))
    if str(e.get("outcome", "")).startswith("falha"):
        e["outcome"] = "failure"
    return e


def _find_log() -> str:
    """The most recent run in logs/demo_*/boundary_log.jsonl."""
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "logs")
    if not os.path.isdir(root):
        raise SystemExit(f"Logs folder not found: {os.path.abspath(root)}")
    candidates = []
    for folder in os.listdir(root):
        path = os.path.join(root, folder, "boundary_log.jsonl")
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            candidates.append(path)
    if not candidates:
        raise SystemExit("No boundary_log.jsonl with content in logs/.")
    return max(candidates, key=os.path.getmtime)


def _read(path: str) -> list:
    events = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                events.append(_normalize(json.loads(line)))
    return events


def _ts(event: dict) -> datetime:
    return datetime.fromisoformat(event["ts"])


def _summary(values: list) -> str:
    if not values:
        return "(no samples)"
    ordered = sorted(values)
    p95 = ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))]
    return (f"n={len(values)}  min={min(values):.3f}  "
            f"median={statistics.median(values):.3f}  "
            f"mean={statistics.mean(values):.3f}  "
            f"p95={p95:.3f}  max={max(values):.3f}  (ms)")


# Signs that something went wrong, even if the scenario "worked". The peers' own logs are
# read too, because their errors show up only there.
FAILURE_MARKS = (
    ("status 5", "peer got a 5xx error from the boundary"),
    ("status 4", "peer got a 4xx error from the boundary"),
    ("Error processing", "exception on the inbound path"),
    ("Erro ao processar", "exception on the inbound path (pre-translation message)"),
    ("Error handling POST", "exception on the inbound path (old message)"),
    ("Traceback", "unhandled exception"),
    # Errors the peers' own programs write, in their own words. Checked against every run in
    # logs/: they mark only real problems (a missing Gradle wrapper, a missing API key, that
    # SPADE line).
    ("ERROR", "error written by the peer's program"),
    ("Exception", "exception (Java or Python)"),
    ("SEVERE", "severe message from Java logging"),
)


def _lines(path: str) -> list:
    """Reads a window log, whatever its encoding.

    PowerShell 5.1's Tee-Object writes UTF-16LE with a BOM.
    """
    with open(path, "rb") as fh:
        raw = fh.read()
    for codec in ("utf-16", "utf-8", "cp1252"):
        try:
            text = raw.decode(codec)
        except (UnicodeDecodeError, UnicodeError):
            continue
        # UTF-16 without a BOM decoded as utf-8 (or vice versa) produces nulls: if any are
        # left, the codec is wrong.
        if "\x00" not in text:
            return text.splitlines()
    return raw.decode("utf-8", errors="replace").splitlines()


def _health(folder: str) -> None:
    """Looks, in the other windows' logs, for error signs the boundary log does not show."""
    print("\n5. RUN HEALTH (logs of the other windows)")
    logs = [f for f in sorted(os.listdir(folder))
            if f.endswith(".txt") and f != "demo_full.txt"]
    if not logs:
        print("   (no window log in this folder — run it through start_demo.bat)")
        return

    any_found = False
    for name in logs:
        found: dict = {}
        lines = _lines(os.path.join(folder, name))
        for i, line in enumerate(lines):
            for mark, explanation in FAILURE_MARKS:
                if mark in line:
                    # A mark in the last lines of a window usually comes from closing the
                    # windows (a peer still talking to one already closed); it is shown, and
                    # said so, rather than hidden.
                    at_end = i >= len(lines) - 3
                    found.setdefault(explanation, []).append(
                        line.strip()[:110] + ("   [last lines of the log]" if at_end else ""))
                    break
        if found:
            any_found = True
            print(f"   {name}:")
            for explanation, lines in found.items():
                print(f"     {len(lines):3}x {explanation}")
                for l in lines[:2]:
                    print(f"          {l}")
        else:
            print(f"   {name}: no failure marks")
    if not any_found:
        print("   No peer reported an error.")


def main() -> None:
    path = sys.argv[1] if len(sys.argv) > 1 else _find_log()
    events = _read(path)
    print("=" * 74)
    print(f"  MEASUREMENTS OF SCENARIO C1")
    print(f"  Log   : {os.path.abspath(path)}")
    print(f"  Events: {len(events)}")
    print("=" * 74)

    # -- 1) boundary cost ----------------------------------------------------
    latencies = [e["latency_ms"] for e in events
                 if e.get("direction") == "delivery" and "latency_ms" in e]
    print("\n1. WAITING TIME IN THE DELIVERY QUEUE")
    print("   " + _summary(latencies))
    print("   Measures from enqueueing to dequeueing. It does NOT include injection into")
    print("   the agent, the start of the plan, the HTTP transport, nor encoding or")
    print("   decoding by the profile. It is therefore not the boundary cost -- and it is")
    print("   also not WESAAC's 'internal injection latency', which goes from enqueueing")
    print("   to the start of the plan. The two will only be comparable when measured")
    print("   under the same definition.")

    # -- 2) crossings per profile --------------------------------------------
    print("\n2. CROSSINGS PER ENCODING PROFILE")
    profiles: dict = {}
    for e in events:
        if e.get("direction") in ("inbound", "outbound"):
            key = (e.get("profile") or "(not recorded)", e["direction"])
            profiles[key] = profiles.get(key, 0) + 1
    if profiles:
        for (profile, direction), n in sorted(profiles.items()):
            print(f"   {profile:16} {direction:8} {n:3}")
    else:
        print("   (none)")

    # -- 3) timeline per incident --------------------------------------------
    print("\n3. TIMELINE PER INCIDENT")
    by_key: dict = {}
    for e in events:
        key = e.get("key")
        if key:
            by_key.setdefault(key, []).append(e)

    for key in sorted(by_key):
        evs = sorted(by_key[key], key=_ts)
        t0 = _ts(evs[0])
        print(f"\n   {key}")
        for e in evs:
            dt = (_ts(e) - t0).total_seconds()
            label = e.get("name") or e.get("outcome") or e.get("direction")
            target = e.get("destination") or e.get("route") or e.get("agent") or ""
            extra = ""
            if e.get("direction") == "delivery" and "latency_ms" in e:
                extra = f"  ({e['latency_ms']:.2f} ms at the boundary)"
            print(f"     +{dt:7.2f}s  {e['direction']:8} {str(target)[:26]:28}"
                  f"{str(label)[:30]}{extra}")
        total = (_ts(evs[-1]) - t0).total_seconds()
        print(f"     total: {total:.2f}s from the first to the last event")

    # -- 4) sends -------------------------------------------------------------
    print("\n4. SEND RESULTS")
    sends = [e for e in events if e.get("direction") == "send"]
    failures = [e for e in sends if str(e.get("outcome", "")).startswith("failure")]
    print(f"   total={len(sends)}  success={len(sends) - len(failures)}  "
          f"failure={len(failures)}")
    for e in failures:
        print(f"     failure: {e.get('url', '')} | {e.get('detail', '')}")

    _health(os.path.dirname(os.path.abspath(path)))

    deadlines = [e for e in events if e.get("direction") == "deadline_expired"]
    discards = [e for e in events if e.get("direction") == "discard"]
    if deadlines or discards:
        print(f"\n   deadlines expired (D3): {len(deadlines)}   discards: {len(discards)}")
        for e in deadlines + discards:
            print(f"     {e}")

    print("\n" + "=" * 74)
    print("  Note: the send failures above are NOT necessarily defects. The field team's")
    print("  HTTP 409 is the refusal because it is busy (D5), and it is precisely what")
    print("  triggers re-deliberation towards Plan B.")
    print("=" * 74)


if __name__ == "__main__":
    main()
