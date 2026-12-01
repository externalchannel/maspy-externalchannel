# -*- coding: utf-8 -*-
"""Battery for P2: the urgency extracted from the call takes part in deliberation.

High, medium and low urgency lead to different plans for the same incident.
"""
import time

from maspy import Admin, Belief
from incident_coordinator import IncidentCoordinator, configure_channel

PORT = 9390


def decide(urgency: str, with_team: bool) -> str:
    """Runs an incident and returns the plan chosen ("A" or "B")."""
    agent = IncidentCoordinator("coordinator")
    Admin().connect_to([agent], [channel])
    Admin().start_agents([agent])
    Admin().start_event.set()
    time.sleep(0.5)

    if with_team:
        agent.add(Belief("provider_available", ("team_alpha",), source="spade"))
        time.sleep(0.3)

    key = f"INC-{urgency[:1].upper()}{'T' if with_team else 'X'}"
    agent._report(key)["incident"] = {
        "type": "damaged_pole", "location": "test street", "urgency": urgency,
    }
    # The organization's authorization is what creates the goal — same path as the real
    # scenario.
    agent.add(Belief("ticket_confirmed", (key, "authorized")))
    time.sleep(1.8)
    decision = agent.last_decision
    agent.stop_cycle()
    time.sleep(0.3)
    return decision


channel = configure_channel(port=PORT)

cases = [
    ("high",   True),
    ("medium", True),
    ("low",    True),
    ("high",   False),
]
results = {}
for urgency, with_team in cases:
    results[(urgency, with_team)] = decide(urgency, with_team)

print()
print("=" * 70)
print("  urgency    in-house team available     plan chosen")
print("-" * 70)
for (urgency, with_team), plan in results.items():
    print(f"  {urgency:9}  {'yes' if with_team else 'no':25}   {plan}")
print("=" * 70)

ok = {
 "1. high urgency with the team -> Plan A (standby team)":
     results[("high", True)] == "A",
 "2. medium urgency with the team FREE -> Plan B (market)":
     results[("medium", True)] == "B",
 "3. low urgency with the team FREE -> Plan B (market)":
     results[("low", True)] == "B",
 "4. high urgency WITHOUT the team -> Plan B (no standby)":
     results[("high", False)] == "B",
 "5. urgency alone changes the decision (2 differs from 1)":
     results[("high", True)] != results[("medium", True)],
}
for k, v in ok.items():
    print(f"  [{'OK ' if v else 'X  '}] {k}")
print()
print("VERDICT:", "ALL OK" if all(ok.values()) else "FAILURES")
print()
print("In cases 1 and 2 everything is identical — same team available, same incident,")
print("same authorization. Only urgency changes, and the decision changes with it. What")
print("chooses is still MASPY's plan selection: urgency is matched by literal in the")
print("trigger, like 'authorized' in ticket_confirmed, and not by an if in the body.")
channel.stop()
