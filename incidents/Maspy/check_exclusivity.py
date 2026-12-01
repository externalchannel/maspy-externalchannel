# -*- coding: utf-8 -*-
"""Battery for P2: the incident handling plans are mutually exclusive and exhaustive.

For every combination of urgency and team availability exactly one plan is applicable, so the
declaration order of the plans is not an implicit policy.
"""
import importlib.util
import io
import os
import re
import sys
import tempfile
import time

from maspy import Admin, Belief

import incident_coordinator as C

PORT_NORMAL   = 9401
PORT_REVERSED = 9402

CASES = [
    # (declared urgency, team available, expected plan)
    ("high",     True,  "A"),
    ("high",     False, "B"),
    ("medium",   True,  "B"),
    ("medium",   False, "B"),
    ("low",      True,  "B"),
    ("low",      False, "B"),
    # outside the enum: normalized to "medium", so it goes to the market. What must NOT
    # happen is being left with no plan at all.
    ("critical", True,  "B"),
]


def run_matrix(module, port):
    """Runs every case against a coordinator module and returns the plans."""
    channel = module.configure_channel(port=port)
    results = {}
    for i, (urgency, with_team, _) in enumerate(CASES):
        agent = module.IncidentCoordinator("coordinator")
        Admin().connect_to([agent], [channel])
        Admin().start_agents([agent])
        Admin().start_event.set()
        time.sleep(0.4)
        if with_team:
            agent.add(Belief("provider_available", ("team_alpha",), source="spade"))
            time.sleep(0.25)
        key = f"INC-E{i:02d}"
        agent._report(key)["incident"] = {
            "type": "damaged_pole", "location": "test street", "urgency": urgency,
        }
        agent.add(Belief("ticket_confirmed", (key, "authorized"),
                         source="work_order_agent@jacamo"))
        time.sleep(1.4)
        results[(urgency, with_team)] = agent.last_decision
        agent.stop_cycle()
        time.sleep(0.2)
    channel.stop()
    time.sleep(0.5)
    return results


def load_with_reversed_order():
    """Loads a copy of the coordinator with the handling plans in reverse order.

    Cuts out the four `@pl(... handle_incident ...)` blocks and reinserts them back to front.
    If declaration order were the policy, this copy would decide differently from the
    original — which is exactly what we want to rule out.
    """
    source = io.open(C.__file__, encoding="utf-8").read()
    start = source.index('    @pl(\n        gain,\n        Goal("handle_incident"')
    end = source.index("    def _negotiate_on_market(")
    middle = source[start:end]

    # splits the blocks at the @pl decorator at method level
    parts = re.split(r"\n(?=    @pl\()", "\n" + middle.strip("\n"))
    parts = [p for p in parts if p.strip()]
    assert len(parts) == 4, f"expected 4 plans, found {len(parts)}"
    reversed_middle = "\n".join(reversed(parts)) + "\n\n"

    new = source[:start] + reversed_middle + source[end:]
    target = os.path.join(tempfile.mkdtemp(), "coordinator_reversed.py")
    io.open(target, "w", encoding="utf-8", newline="\n").write(new)

    spec = importlib.util.spec_from_file_location("coordinator_reversed", target)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["coordinator_reversed"] = mod
    spec.loader.exec_module(mod)
    return mod


print("A. matrix in the normal declaration order")
normal = run_matrix(C, PORT_NORMAL)

print("B. same matrix with the plan declarations REVERSED")
reversed_ = run_matrix(load_with_reversed_order(), PORT_REVERSED)


# -------------------------------------------------------------------------------------- C.
# authorization x denial, in `ticket_confirmed`
#
# This part is the same proof as parts A and B, applied to that pair. The status goes
# through the route's transform function, as in the real run, which is why the never-seen
# status reaches the agent already reduced to "unrecognized".
# --------------------------------------------------------------------------------------
PORT_WO_NORMAL   = 9403
PORT_WO_REVERSED = 9404

WO_CASES = [
    # (status returned by the work order system, expected outcome)
    ("authorized",                      "authorization"),
    ("denied_no_qualified_electrician", "denial"),
    ("failed_to_open_work_order",       "denial"),
    ("never_seen_status",               "denial"),
]


def run_confirmations(module, port):
    channel = module.configure_channel(port=port)
    results = {}
    for i, (status, _) in enumerate(WO_CASES):
        agent = module.IncidentCoordinator("coordinator")
        Admin().connect_to([agent], [channel])
        Admin().start_agents([agent])
        Admin().start_event.set()
        time.sleep(0.4)
        key = f"INC-S{i:02d}"
        agent._report(key)["incident"] = {
            "type": "damaged_pole", "location": "test street", "urgency": "medium",
        }
        values = module.transform_work_order_confirmation(
            {"content": f'ticket_status("{key}",{status})'})
        agent.add(Belief("ticket_confirmed", values, source="work_order_agent@jacamo"))
        time.sleep(1.4)
        if agent.last_decision is not None:
            results[status] = "authorization"
        elif agent.has(Belief("incident_pending", (key,))):
            results[status] = "denial"
        else:
            results[status] = None
        agent.stop_cycle()
        time.sleep(0.2)
    channel.stop()
    time.sleep(0.5)
    return results


def load_with_reversed_confirmation():
    """A copy of the coordinator with the `ticket_confirmed` plans in reverse order."""
    source = io.open(C.__file__, encoding="utf-8").read()
    start = source.index('    @pl(gain, Belief("ticket_confirmed", (Any, "authorized")))')
    end = source.index("    def _hold_on_denial(")
    middle = source[start:end]
    parts = re.split(r"\n(?=    @pl\()", "\n" + middle.strip("\n"))
    parts = [p for p in parts if p.strip()]
    assert len(parts) == 4, f"expected 4 ticket_confirmed plans, found {len(parts)}"
    reversed_wo = "\n".join(reversed(parts)) + "\n\n"
    new = source[:start] + reversed_wo + source[end:]
    target = os.path.join(tempfile.mkdtemp(), "coordinator_wo_reversed.py")
    io.open(target, "w", encoding="utf-8", newline="\n").write(new)
    spec = importlib.util.spec_from_file_location("coordinator_wo_reversed", target)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["coordinator_wo_reversed"] = mod
    spec.loader.exec_module(mod)
    return mod


print("C. authorization x denial, in normal order and with the plans REVERSED")
wo_normal = run_confirmations(C, PORT_WO_NORMAL)
wo_reversed = run_confirmations(load_with_reversed_confirmation(), PORT_WO_REVERSED)
print()
for status, expected in WO_CASES:
    print(f"  {status:34} expected={expected:13} normal={str(wo_normal[status]):13} "
          f"reversed={wo_reversed[status]}")

print()
print("=" * 74)
print(f"  {'urgency':10} {'team':8} {'expected':10} {'normal':8} {'reversed':10}")
print("-" * 74)
for urgency, with_team, expected in CASES:
    n = normal[(urgency, with_team)]
    v = reversed_[(urgency, with_team)]
    mark = " " if (n == expected and v == expected) else " <<<"
    print(f"  {urgency:10} {'yes' if with_team else 'no':8} {expected:10} "
          f"{str(n):8} {str(v):10}{mark}")
print("=" * 74)

ok = {
 "1. every case selects some plan (exhaustiveness)":
     all(v is not None for v in normal.values()),
 "2. every case selects the expected plan":
     all(normal[(u, e)] == exp for u, e, exp in CASES),
 "3. an urgency outside the enum does not leave the goal unhandled":
     normal[("critical", True)] == "B",
 "4. reversing the declaration order changes no result at all":
     normal == reversed_,
 "5. each work order status goes to the expected plan, including the never-seen one":
     all(wo_normal[s] == exp for s, exp in WO_CASES),
 "6. reversing the ticket_confirmed plans changes no result at all":
     wo_normal == wo_reversed,
}
for k, v in ok.items():
    print(f"  [{'OK ' if v else 'X  '}] {k}")
print()
print("VERDICT:", "ALL OK" if all(ok.values()) else "FAILURES")
print()
print("Check 4 is the one that answers the review: if declaration order were policy, the")
print("two columns would diverge. Since they do not, the discrimination lives in the")
print("triggers and contexts, not in the order in which they were written.")
