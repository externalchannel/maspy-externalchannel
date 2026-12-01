# -*- coding: utf-8 -*-
"""
series_driver.py
================
Drives ONE run of the series of ten full runs (docs/series-protocol.md, section 4): the 14
texts of the 10/01 run, in 15 phases, over HTTP.

It is `http_script.py` generalized. The same principle: it does not sleep for fixed times
between phases. It watches the boundary log and the plan trace, which the coordinator writes
live, and moves on when the expected event shows up -- or when the phase timeout runs out.
A phase that times out is recorded and the driver goes on; it never aborts the run, because a
path not taken is a result to diagnose (coverage not obtained), not a reason to stop.

The paths in the comments are PREDICTIONS, not criteria: which plan handles an incident
depends on the urgency Gemini assigns and on the state of the team. The driver only creates
the conditions (for example, sends the second call of a pair while the team is busy) and
records what happened.

At the end it writes the END MARK (UTC) that closes the observation window (section 4 of the
protocol) and a JSON summary of the phases.

It does not start the platforms: `series_run.py` does that, and calls this script.

Usage:
    python series_driver.py --log <boundary_log.jsonl> --trace <plan_trace.jsonl> \
                            --summary <driver.json>
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone

import requests

from staff_roster import _jacamo_ip

CALL_URL = "http://localhost:9200/call"

# The 14 texts of the 10/01 run (docs/evidence/c1-run-20261001.md), the last run that
# exercised every plan of the coordinator.
T1 = "There is a branch touching the wiring in the central square."
T2 = "There is a fallen pole blocking the main street of the city."
# T3 changed on 2026-11-12 (author's decision): "There is exposed wiring near the school, very
# dangerous." describes a potential risk, which the prompt's criteria classify as medium (the
# tone does not raise it); it came back medium in pilots P4 and P5 and went to JADE, so the
# refusal of phase 5 did not happen. Sparks in progress are high by the same criteria (3 of 3
# in a check against Flash-Lite, against 2 of 3 for the old text).
T3 = "The wiring near the school is throwing sparks."
T4 = "The city center has no power supply."
T5 = "The street lights on the main avenue are flickering."
T6 = "A car hit a pole and it fell onto the avenue."
T7 = "A transformer is on fire."
T8 = "The city hospital has no power supply."
T9 = "The whole city has no power supply."
T10 = "A truck tore down the power lines."
N1 = "good morning, what are your opening hours?"
N2 = "thank you for yesterday's service, you were very quick"
N3 = "my electricity bill came out very expensive this month, I want to dispute it"
N4 = "I want to transfer the account to my name"

# Final events of an incident, as delivered structures (boundary log, `delivery`). A
# `no_reply` is not final: the coordinator re-deliberates on it (D3/D5).
FINAL = ("service_completed_spade", "service_completed_jade", "service_failed_jade")

# Non-incident outcomes, as plans of the coordinator (plan trace). A call that Gemini could
# not structure also ends here: receive_call_text reports it and returns.
NOT_A_TICKET = ("discard_non_incident",)

# How long to wait for one event. [PILOT] in the protocol; these are the proposed values.
WAIT_S = float(os.environ.get("SERIES_WAIT_S", "240"))       # one call: Gemini + JaCaMo
TEAM_S = float(os.environ.get("SPADE_EXECUTION_TIME_S", "120")) + 120.0
CLOSE_S = float(os.environ.get("SERIES_CLOSE_S", "300"))      # all incidents final
ANNOUNCE_CYCLE_S = 35.0                                        # one SPADE announcement + 5 s
GRACE_S = 5.0


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Watch:
    """Reads the boundary log and the plan trace incrementally (by offset)."""

    def __init__(self, log_path: str, trace_path: str):
        self.files = {"log": log_path, "trace": trace_path}
        self.pos = {"log": 0, "trace": 0}
        self.events = {"log": [], "trace": []}

    def poll(self) -> None:
        for k, path in self.files.items():
            if not os.path.isfile(path):
                continue
            with open(path, "r", encoding="utf-8") as fh:
                fh.seek(self.pos[k])
                while True:
                    line = fh.readline()
                    if not line or not line.endswith("\n"):
                        break               # a line still being written comes back later
                    self.pos[k] = fh.tell()
                    try:
                        self.events[k].append(json.loads(line))
                    except json.JSONDecodeError:
                        continue

    # --- queries on the boundary log ---------------------------------------------------------
    def log(self):
        return self.events["log"]

    def trace(self):
        return self.events["trace"]

    def ticket_keys(self) -> list:
        """Incident keys in the order their ticket left for JaCaMo."""
        seen = []
        for e in self.log():
            if (e.get("direction") == "outbound" and e.get("name") == "new_ticket"
                    and e.get("key") and e["key"] not in seen):
                seen.append(e["key"])
        return seen

    def delivered(self, name: str, key=None) -> list:
        return [e for e in self.log() if e.get("direction") == "delivery"
                and e.get("name") == name and (key is None or e.get("key") == key)]

    def outbound_to(self, destination: str, key: str) -> list:
        return [e for e in self.log() if e.get("direction") == "outbound"
                and e.get("destination") == destination and e.get("key") == key]

    def ticket_status(self, key: str) -> list:
        out = []
        for e in self.delivered("ticket_confirmed"):
            v = e.get("values")
            if isinstance(v, list) and len(v) >= 2 and v[0] == key:
                out.append(v[1])
        return out

    def final(self, key: str) -> bool:
        return any(self.delivered(n, key) for n in FINAL)

    def team_idle(self) -> bool:
        """The coordinator believes the team is available AND the team is not executing.

        An announcement after the last completion or refusal of the team, and every
        delegation to the team already completed or refused.
        """
        def ts(e):
            return e.get("ts", "")
        anns = [ts(e) for e in self.delivered("provider_available")]
        if not anns:
            return False
        closing = [ts(e) for e in self.delivered("service_completed_spade")
                   + self.delivered("service_refused_spade")]
        if closing and max(anns) <= max(closing):
            return False
        for e in self.log():
            if e.get("direction") == "outbound" and e.get("destination") == "field_team":
                k = e.get("key")
                if not (self.delivered("service_completed_spade", k)
                        or self.delivered("service_refused_spade", k)):
                    return False
        return True

    # --- queries on the plan trace -----------------------------------------------------------
    def plans(self, name: str) -> list:
        return [e for e in self.trace() if e.get("kind") == "plan" and e.get("plan") == name]

    def llm_failures(self) -> list:
        return [e for e in self.trace() if e.get("kind") == "llm" and not e.get("ok")]


class Driver:
    def __init__(self, watch: Watch):
        self.w = watch
        self.phases = []
        self.texts = {}           # text -> incident key (or the non-ticket outcome)

    # --- primitives --------------------------------------------------------------------------
    def wait(self, condition, timeout: float, what: str) -> bool:
        limit = time.time() + timeout
        last = 0.0
        while time.time() < limit:
            self.w.poll()
            if condition():
                return True
            if time.time() - last >= 30:
                print(f"      ... waiting for {what} ({int(limit - time.time())} s left)",
                      flush=True)
                last = time.time()
            time.sleep(0.5)
        self.w.poll()
        return condition()

    def send(self, text: str) -> dict:
        record = {"text": text, "sent": now_iso()}
        try:
            r = requests.post(CALL_URL, json={"text": text}, timeout=15)
            record["http_status"] = r.status_code
        except requests.RequestException as exc:
            record["http_status"] = None
            record["error"] = f"{type(exc).__name__}: {exc}"
        print(f'    POST /call "{text}" -> {record.get("http_status")}', flush=True)
        return record

    def call(self, text: str) -> dict:
        """Sends a call and waits for it to become a ticket or a non-ticket outcome.

        The coordinator numbers incidents in the order it registers them, and the driver
        sends one call at a time and waits for its outcome, so the first new key (or the
        first new non-ticket plan) belongs to this call.
        """
        keys_before = set(self.w.ticket_keys())
        nt_before = sum(len(self.w.plans(p)) for p in NOT_A_TICKET)
        fail_before = len(self.w.llm_failures())
        rec = self.send(text)

        def outcome():
            new = [k for k in self.w.ticket_keys() if k not in keys_before]
            if new:
                rec["key"] = new[0]
                return True
            if sum(len(self.w.plans(p)) for p in NOT_A_TICKET) > nt_before:
                rec["key"] = None
                rec["outcome"] = "not_an_incident"
                return True
            if len(self.w.llm_failures()) > fail_before:
                rec["key"] = None
                rec["outcome"] = "llm_unavailable"
                return True
            return False

        if not self.wait(outcome, WAIT_S, "the call to become a ticket or be refused"):
            rec["key"] = None
            rec["outcome"] = "timeout"
        rec["resolved"] = now_iso()
        self.texts[text] = rec.get("key") or rec.get("outcome")
        print(f"      -> {rec.get('key') or rec.get('outcome')}", flush=True)
        return rec

    def phase(self, number: int, label: str, body) -> None:
        print(f"\nPHASE {number:2} - {label}", flush=True)
        entry = {"phase": number, "label": label, "start": now_iso(), "waits": []}
        self._entry = entry
        try:
            body(entry)
        except Exception as exc:                 # never abort the run
            entry["error"] = f"{type(exc).__name__}: {exc}"
            print(f"      ERROR in phase {number}: {entry['error']}", flush=True)
        entry["end"] = now_iso()
        self.phases.append(entry)

    def expect(self, entry, condition, timeout, what) -> bool:
        ok = self.wait(condition, timeout, what)
        entry["waits"].append({"what": what, "ok": ok, "at": now_iso()})
        if not ok:
            print(f"      TIMEOUT: {what}", flush=True)
        return ok

    # --- the 15 phases -----------------------------------------------------------------------
    def run(self) -> None:
        d = self
        w = self.w
        st = {}

        def p1(e):
            r = d.call(T1)
            e["calls"] = [r]
            st["k1"] = r.get("key")
            if st["k1"]:
                d.expect(e, lambda: "denied_no_qualified_electrician" in w.ticket_status(st["k1"]),
                         WAIT_S, "the denial of the ticket")

        def p2(e):
            url = f"http://{_jacamo_ip()}:8080/agents/work_order_agent/inbox"
            payload = {"performative": "tell", "sender": "roster@utility",
                       "content": "electrician_available"}
            try:
                r = requests.post(url, json=payload, timeout=10)
                e["electrician_http_status"] = r.status_code
            except requests.RequestException as exc:
                e["electrician_error"] = f"{type(exc).__name__}: {exc}"
            print(f"    electrician on shift -> {e.get('electrician_http_status')}", flush=True)
            if st.get("k1"):
                d.expect(e, lambda: "authorized" in w.ticket_status(st["k1"]), WAIT_S,
                         "the authorization after the electrician")
                d.expect(e, lambda: w.final(st["k1"]), WAIT_S, "the end of the first incident")

        def p_guard(text):
            def body(e):
                e["calls"] = [d.call(text)]
            return body

        def p_team_call(tag, text, wait_final=False):
            def body(e):
                d.expect(e, w.team_idle, TEAM_S, "the team to be idle and announced")
                r = d.call(text)
                e["calls"] = [r]
                st[tag] = r.get("key")
                k = st[tag]
                if k:
                    d.expect(e, lambda: bool(w.outbound_to("field_team", k)
                                             or w.outbound_to("jade_provider", k)),
                             WAIT_S, "the incident to be dispatched")
                    if wait_final:
                        d.expect(e, lambda: w.final(k), TEAM_S, "the end of the incident")
            return body

        def p_refusal(tag, busy_tag, text):
            def body(e):
                busy = st.get(busy_tag)
                if busy:
                    d.expect(e, lambda: bool(w.outbound_to("field_team", busy)), WAIT_S,
                             "the delegation that ties up the team")
                r = d.call(text)
                e["calls"] = [r]
                st[tag] = r.get("key")
                k = st[tag]
                if k:
                    d.expect(e, lambda: bool(w.outbound_to("jade_provider", k))
                             or bool(w.delivered("service_completed_spade", k)),
                             WAIT_S, "the refusal and the re-deliberation")
            return body

        def p_direct(tag, refused_tag, busy_tag, text):
            def body(e):
                ref = st.get(refused_tag)
                busy = st.get(busy_tag)
                # The team refuses only an incident delegated to it while it is busy with
                # another. So the refusal is expected only when (1) the previous incident
                # was delegated to the team (structured below high it goes to JADE: pilots
                # P4 and P5), (2) the one that keeps the team busy was delegated too (in P7
                # its call failed and the team stayed free) and (3) that one had not
                # completed when the previous incident was delegated. Otherwise no refusal
                # can come, and waiting for one only spends WAIT_S (240 s).
                sent_ref = w.outbound_to("field_team", ref) if ref else []
                sent_busy = w.outbound_to("field_team", busy) if busy else []
                done_busy = w.delivered("service_completed_spade", busy) if busy else []
                e["refusal_expected"] = bool(
                    sent_ref and sent_busy
                    and (not done_busy or done_busy[0].get("ts", "") > sent_ref[0].get("ts", "")))
                if e["refusal_expected"]:
                    d.expect(e, lambda: bool(w.delivered("service_refused_spade", ref)),
                             WAIT_S, "the refusal that drops the team belief")
                e["team_still_busy_when_sent"] = bool(
                    busy and not w.delivered("service_completed_spade", busy))
                r = d.call(text)
                e["calls"] = [r]
                st[tag] = r.get("key")
                k = st[tag]
                if k:
                    d.expect(e, lambda: bool(w.outbound_to("jade_provider", k)
                                             or w.outbound_to("field_team", k)),
                             WAIT_S, "the incident to be dispatched")
            return body

        def p_after_completion(busy_tag, text):
            def body(e):
                busy = st.get(busy_tag)
                if busy:
                    d.expect(e, lambda: w.final(busy), TEAM_S, "the team's job to end")
                e["calls"] = [d.call(text)]
            return body

        def p_low(e):
            r = d.call(T5)
            e["calls"] = [r]
            k = r.get("key")
            if k:
                d.expect(e, lambda: w.final(k), WAIT_S, "the end of the incident")

        self.phase(1, "T1 before the electrician: denied and held", p1)
        self.phase(2, "electrician on shift: reassessment, authorization, Plan B medium", p2)
        self.phase(3, "N1 not an incident", p_guard(N1))
        self.phase(4, "T2 Plan A (team idle)", p_team_call("k2", T2))
        self.phase(5, "T3 while the team is busy: refusal and re-deliberation",
                   p_refusal("k3", "k2", T3))
        self.phase(6, "T4 with the team believed unavailable: Plan B high",
                   p_direct("k4", "k3", "k2", T4))
        self.phase(7, "N2 not an incident, after the team's job", p_after_completion("k2", N2))
        self.phase(8, "T5 Plan B low", p_low)
        self.phase(9, "T6 Plan A, to the end", p_team_call("k6", T6, wait_final=True))
        self.phase(10, "T7 Plan A (team idle)", p_team_call("k7", T7))
        self.phase(11, "T8 while the team is busy: refusal and re-deliberation",
                   p_refusal("k8", "k7", T8))
        self.phase(12, "T9 with the team believed unavailable: Plan B high",
                   p_direct("k9", "k8", "k7", T9))
        self.phase(13, "N3 not an incident, after the team's job", p_after_completion("k7", N3))
        self.phase(14, "N4 not an incident", p_guard(N4))
        self.phase(15, "T10 Plan A, to the end", p_team_call("k10", T10, wait_final=True))

        # Closing: every incident born in the run reaches a final event, or the timeout.
        print("\nCLOSING", flush=True)
        keys = list(w.ticket_keys())
        all_final = self.wait(lambda: all(w.final(k) for k in w.ticket_keys()), CLOSE_S,
                              "every incident to reach a final event")
        self.closing = {"keys": w.ticket_keys(), "all_final": all_final,
                        "not_final": [k for k in w.ticket_keys() if not w.final(k)]}
        print(f"    incidents: {len(keys)}; all final: {all_final}", flush=True)
        print(f"    waiting {ANNOUNCE_CYCLE_S:.0f} s (one announcement cycle)", flush=True)
        time.sleep(ANNOUNCE_CYCLE_S)
        self.end_mark = now_iso()
        print(f"END MARK {self.end_mark}", flush=True)
        time.sleep(GRACE_S)


def main() -> None:
    ap = argparse.ArgumentParser(description="Drives one run of the series.")
    ap.add_argument("--log", required=True)
    ap.add_argument("--trace", required=True)
    ap.add_argument("--summary", required=True)
    args = ap.parse_args()

    watch = Watch(args.log, args.trace)
    watch.poll()
    driver = Driver(watch)
    print("=" * 78)
    print("  SERIES DRIVER - 14 texts, 15 phases (docs/series-protocol.md)")
    print(f"  boundary log: {args.log}")
    print(f"  plan trace  : {args.trace}")
    print("=" * 78, flush=True)
    started = now_iso()
    driver.run()
    summary = {
        "started": started,
        "end_mark": driver.end_mark,
        "grace_s": GRACE_S,
        "waits_s": {"call": WAIT_S, "team": TEAM_S, "close": CLOSE_S},
        "phases": driver.phases,
        "texts": driver.texts,
        "closing": driver.closing,
    }
    with open(args.summary, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=2)
    timeouts = [(p["phase"], x["what"]) for p in driver.phases for x in p["waits"]
                if not x["ok"]]
    print("\nSUMMARY")
    print(f"  phases with a timeout: {len({p for p, _ in timeouts})}")
    for p, what in timeouts:
        print(f"    phase {p}: {what}")
    print(f"  summary: {args.summary}")


if __name__ == "__main__":
    sys.exit(main())
