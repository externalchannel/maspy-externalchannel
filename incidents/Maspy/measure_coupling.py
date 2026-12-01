# -*- coding: utf-8 -*-
"""Battery for P1: no protocol identifier inside the agent class.

Counts URLs, ports, FIPAMessage, ExternalChannel, literal performatives and notify() in the
coordinator class. The criterion is zero.
"""
import io
import os
import re

TARGETS = {
    "literal URL":        r"https?://",
    "port":               r"\b(9000|9200|8080|6000|7000|5000)\b",
    "FIPAMessage":        r"FIPAMessage",
    "ExternalChannel":    r"ExternalChannel",
    "performative":       r"[\"'](inform|request|cfp|propose|tell|agree|refuse|failure)[\"']",
    "notify()":           r"\.notify\(",
}


def class_body(path, name):
    src = io.open(path, encoding="utf-8", errors="replace").read().split("\n")
    i = next(k for k, l in enumerate(src) if l.startswith(f"class {name}"))
    j = next((k for k in range(i + 1, len(src))
              if src[k].startswith(("def ", "class ")) and not src[k].startswith(" ")),
             len(src))
    return src[i:j], i + 1


def measure(path, name, label):
    body, first = class_body(path, name)
    useful = [l for l in body if l.strip() and not l.strip().startswith("#")]
    print(f"\n{label}")
    print(f"  file: {path}")
    print(f"  class {name}: {len(body)} lines (starting at line {first})")
    total = 0
    for key, pattern in TARGETS.items():
        found = [(first + k, l.strip()[:78])
                 for k, l in enumerate(body)
                 if re.search(pattern, l) and not l.strip().startswith("#")]
        if found:
            total += len(found)
            print(f"    {key}: {len(found)}")
            for n, l in found[:3]:
                print(f"       L{n}: {l}")
    if total == 0:
        print("    no protocol identifier")
    print(f"  TOTAL: {total}")
    return total


HERE = os.path.dirname(os.path.abspath(__file__))
POC = os.path.normpath(
    os.path.join(HERE, "..", "..", "experimento", "Maspy", "veiculo_maspy.py")
)
CURRENT = os.path.join(HERE, "incident_coordinator.py")

# What P1 requires: ZERO protocol identifiers in this dissertation's agent.
# Measured here, in this repository, without depending on anything external.
current = measure(CURRENT, "IncidentCoordinator", "This dissertation's agent")

# OPTIONAL context. If it is not there, says it skipped it: missing historical comparison
# material is not a failure of the agent, and cannot bring the property down.
before = None
if os.path.isfile(POC):
    before = measure(POC, "Veiculo", "WESAAC PoC (context, optional)")
else:
    print()
    print("WESAAC PoC (context, optional)")
    print(f"  not found at: {POC}")
    print("  -> comparison SKIPPED. It lives outside this repository and is NOT a criterion.")

print()
print("=" * 70)
if before is not None:
    print(f"  context: before (WESAAC) {before} identifiers -> now {current}")
print(f"  PROTOCOL IDENTIFIERS IN THE AGENT: {current}")
print(f"  P1 CRITERION: {'MET' if current == 0 else 'NOT MET'} (requires 0)")
print("=" * 70)
