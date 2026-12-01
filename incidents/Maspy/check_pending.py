# -*- coding: utf-8 -*-
"""Battery for P2: an incident denied for lack of authorization is not lost.

The incident waits, and when the organization authorizes it later, it is handled without anyone
sending the call again.
"""
import queue
import time

from maspy import Admin, Belief, Any
from incident_coordinator import IncidentCoordinator, configure_channel

PORT = 9397
KEY = "INC-P01"

channel = configure_channel(port=PORT)
agent = IncidentCoordinator("coordinator")
Admin().connect_to([agent], [channel])
Admin().start_agents([agent])
Admin().start_event.set()
time.sleep(0.8)

# The standby team is free, and the incident is urgent: if authorization comes, the
# expected path is Plan A.
agent.add(Belief("provider_available", ("team_alpha",), source="spade"))
agent._report(KEY)["incident"] = {
    "type": "damaged_pole", "location": "test street", "urgency": "high",
}
time.sleep(0.4)

# ---------------------------------------------- 1) the organization DENIES
agent.add(Belief("ticket_confirmed",
                 (KEY, "denied_no_qualified_electrician"),
                 source="work_order_agent@jacamo"))
time.sleep(1.5)

rep = agent.reports[KEY]
waiting = agent.get(Belief("incident_pending", (KEY,)))
plan_after_denial = rep.get("plan")
decision_after_denial = agent.last_decision

# ------------------------------- 2) the organization reassesses and AUTHORIZES
agent.add(Belief("ticket_confirmed", (KEY, "authorized"),
                 source="work_order_agent@jacamo"))
time.sleep(2.0)

rep = agent.reports[KEY]
still_waiting = agent.get(Belief("incident_pending", (KEY,)))
events = rep["events"]

# ------- 3) an incident that was NEVER pending must not produce noise
# MASPY's `get()` prints "Does not contain Belief like ..." when it finds nothing, and most
# incidents were never pending. That same slip has already shown up three times in this
# project (in the refusal's rm, in the guard's get, and here), always visible only in a real
# run. This check reads MASPY's print queue directly, which is the only way to catch it
# without depending on eyes on a window.
def _drain():
    lines = []
    while True:
        try:
            lines.append(str(Admin().print_queue.get_nowait()))
        except queue.Empty:
            return lines

_drain()
agent._report("INC-P02")["incident"] = {
    "type": "exposed_wiring", "location": "another street", "urgency": "high",
}
agent.add(Belief("ticket_confirmed", ("INC-P02", "authorized"),
                 source="work_order_agent@jacamo"))
time.sleep(1.5)
noise = [l for l in _drain() if "Does not contain" in l]

print()
print("=" * 72)
print("  AFTER THE DENIAL")
print(f"    plan              : {plan_after_denial!r}")
print(f"    commitment open   : {'yes' if waiting else 'no'}")
print(f"    plan executed     : {decision_after_denial!r}")
print()
print("  AFTER THE ORGANIZATION'S REASSESSMENT")
print(f"    plan              : {rep.get('plan')!r}")
print(f"    commitment open   : {'yes' if still_waiting else 'no'}")
print(f"    plan executed     : {agent.last_decision!r}")
print()
print("  HISTORY RECORDED IN THE REPORT")
for e in events:
    print(f"    - {e}")
print("=" * 72)

ok = {
 "1. the denial does NOT close the incident":
     plan_after_denial == "waiting for the organization's authorization",
 "2. the denial does NOT run a handling plan":
     decision_after_denial is None,
 "3. the coordinator keeps the commitment open":
     waiting is not None,
 "4. the later authorization resumes the incident":
     agent.last_decision == "A",
 "5. the pending commitment is closed on resuming":
     still_waiting is None,
 "6. the report keeps the denial AND the resumption":
     any("DENIED" in e for e in events)
     and any("pending ticket reassessed" in e for e in events),
 "7. there is no new plan for the happy path: it is the same ticket_confirmed":
     any("ticket authorized" in e for e in events),
 "8. an incident that was never pending produces no lookup noise":
     noise == [],
}
for k, v in ok.items():
    print(f"  [{'OK ' if v else 'X  '}] {k}")
print()
print("VERDICT:", "ALL OK" if all(ok.values()) else "FAILURES")
agent.stop_cycle()
channel.stop()
