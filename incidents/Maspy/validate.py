# -*- coding: utf-8 -*-
"""Runs the validation protocol and reports the result per property.

The property -> battery mapping lives here. Each property is met only if every battery that
covers it passes.

Usage:
    python validate.py              # runs everything
    python validate.py P2 P3        # runs only the given properties
"""
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))

# property -> (statement, [batteries])
PROPERTIES = {
    "P1": ("Independence of the BDI logic from the external platform",
           ["measure_coupling.py", "checks_phase4.py"]),
    "P2": ("Preservation of BDI deliberation in the face of external information",
           ["check_urgency.py", "check_exclusivity.py", "check_pending.py",
            "check_inputs.py"]),
    "P3": ("Encoding heterogeneity without changing the agent",
           ["check_encoding_profiles.py"]),
    "P4": ("Transport replacement without changing the logic",
           ["check_transport.py"]),
    "P5": ("Traceability of cross-platform interaction",
           ["check_encoding_profiles.py", "check_transport.py"]),
    "P7": ("A message that is not an incident produces no action in the world",
           ["check_free_text_input.py"]),
    "P8": ("An inconsistent structure does not tie up the standby team",
           ["check_structural_coherence.py"]),
    "P9": ("Queue saturation is declared, not silent",
           ["check_queue_saturation.py"]),
    "P10": ("Sender authenticity, beyond the channel token",
            ["check_sender_authenticity.py"]),
    "P11": ("MASPY systems in separate processes interoperate with identity and "
            "authenticity", ["check_multiprocess.py"]),
    "P13": ("Every refusal by the boundary is declared and logged",
            ["check_refusal_log.py"]),
    "P14": ("An external message produces a goal that fires a plan through the native "
            "mechanism", ["check_inbound_goal.py"]),
    "P15": ("A declared reply deadline is kept: a missing reply reaches the agent as "
            "no_reply, and a refused reply does not end the wait",
            ["check_deadline.py"]),
    "P16": ("Every accepted message reaches one recorded outcome, also when the delivery "
            "fails and when the channel stops", ["check_outcomes.py"]),
    "P17": ("Starting and stopping the channel are explicit and leave nothing running",
            ["check_lifecycle.py"]),
    "P18": ("The platforms' own transports (JADE HTTP-MTP, SPADE XMPP) carry the "
            "boundary's messages: route by metadata, conversation kept, transport identity "
            "only when proven (exp2_nativo, A4)", ["check_native_transports.py"]),
}

# Two blocks, and the distinction matters when reading the result:
#
#   CONTRIBUTION (P1, P3, P4, P5, P9, P10, P11, P13, P14, P15, P16, P17) — properties of the
#   ExternalChannel. They are the ones that support the thesis: independence of the BDI
#   logic, encoding heterogeneity, transport replacement, traceability, resistance to
#   saturation and sender authenticity. None depends on the power-grid domain.
#
#   SCENARIO (P2, P7, P8) — robustness of the demonstration. P2 lives on the border of the
#   two: it is about preserved BDI deliberation, but measured with domain plans.
#
# An evaluator who wants to judge the CONTRIBUTION can run only the first block:
#     python validate.py P1 P3 P4 P5 P9 P10 P11 P13 P14 P15 P16 P17 P18
BLOCKS = {
    "contribution": ["P1", "P3", "P4", "P5", "P9", "P10", "P11", "P13", "P14", "P15", "P16",
                     "P17", "P18"],
    "scenario":     ["P2", "P7", "P8"],
}

# How to decide whether each battery passed.
def _verdict(name: str, output: str) -> "tuple[bool, str]":
    if name == "checks_phase4.py":
        # The battery prints each criterion TWICE -- once at the end of the test and again in
        # the summary. We count per criterion, not per line.
        vs = dict(re.findall(r"^(4\.\d+): (PASSED|FAILED)", output, re.M))
        passed = [k for k, v in vs.items() if v == "PASSED"]
        return (bool(vs) and len(passed) == len(vs),
                f"{len(passed)}/{len(vs)} Phase 4 criteria")
    if name == "measure_coupling.py":
        # The criterion is the number for THIS DISSERTATION'S AGENT, measured in this
        # repository. When the PoC is present, the "before" goes into the detail as
        # context.
        m = re.search(r"PROTOCOL IDENTIFIERS IN THE AGENT: (\d+)", output)
        if not m:
            return False, "could not measure the agent"
        now = int(m.group(1))
        ctx = re.search(r"before \(WESAAC\) (\d+) identifiers", output)
        detail = (f"{ctx.group(1)} -> {now} protocol identifiers in the agent"
                  if ctx else
                  f"{now} protocol identifiers in the agent")
        return now == 0, detail
    if "VERDICT: ALL OK" in output:
        n = len(re.findall(r"\[OK ?\]", output))
        return True, f"{n} checks"
    failures = re.findall(r"\[X\s*\]\s*(.+)", output)
    return False, (failures[0].strip()[:60] if failures else "no verdict in the output")


def run(name: str) -> "tuple[bool, str, float]":
    t0 = time.perf_counter()
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    try:
        p = subprocess.run([sys.executable, os.path.join(HERE, name)],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=400, cwd=HERE, env=env)
        output = (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return False, "exceeded 400s", time.perf_counter() - t0
    ok, detail = _verdict(name, output)
    if not ok and detail == "no verdict in the output":
        # The battery stopped before printing a verdict: show where, so the cause is visible.
        tail = [line for line in output.splitlines() if line.strip()][-8:]
        print("    last lines of the battery:", flush=True)
        for line in tail:
            print(f"      {line[:160]}", flush=True)
    if ok and p.returncode != 0:
        ok, detail = False, f"exit code {p.returncode} after: {detail}"
    return ok, detail, time.perf_counter() - t0


def main() -> None:
    requested = [a.upper() for a in sys.argv[1:]] or list(PROPERTIES)
    unknown = [p for p in requested if p not in PROPERTIES]
    if unknown:
        raise SystemExit(f"unknown property: {unknown}. "
                         f"Known: {list(PROPERTIES)}")

    batteries = []
    for p in requested:
        for b in PROPERTIES[p][1]:
            if b not in batteries:
                batteries.append(b)

    missing = [b for b in batteries if not os.path.isfile(os.path.join(HERE, b))]
    if missing:
        raise SystemExit(f"protocol battery(ies) not found: {missing}")

    print("=" * 78)
    print("  VALIDATION PROTOCOL -- scenario C1")
    print(f"  properties: {', '.join(requested)}")
    print(f"  batteries : {len(batteries)}  (may take a few minutes)")
    print("=" * 78)

    result = {}
    for b in batteries:
        print(f"\n  running {b} ...", flush=True)
        ok, detail, s = run(b)
        result[b] = (ok, detail)
        print(f"    {'OK ' if ok else 'FAILED'}  {detail}  ({s:.0f}s)", flush=True)

    print()
    print("=" * 78)
    print("  RESULT PER PROPERTY")
    print("-" * 78)
    all_ok = True
    for p in requested:
        statement, bs = PROPERTIES[p]
        ok = all(result[b][0] for b in bs)
        all_ok = all_ok and ok
        print(f"  [{'OK ' if ok else 'X  '}] {p}  {statement}")
        for b in bs:
            mark = "ok " if result[b][0] else "X  "
            print(f"          {mark} {b:32} {result[b][1]}")
    print("=" * 78)
    print("  VERDICT:", "PROTOCOL MET" if all_ok else "SOME PROPERTY NOT MET")
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
