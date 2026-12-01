"""Battery for P1: plan discrimination and the swap test.

Same initial state and goal, with and without the external beliefs, select different plans; and
the same agent code receives the belief through the native Channel and through the
ExternalChannel with the same effect.
"""

import time

import requests

from maspy import Admin, Agent, Any, Belief, Channel, Goal, gain, pl, tell
from incident_coordinator import (
    IncidentCoordinator, configure_channel, CHANNEL_PORT,
)

NATIVE_CHANNEL = "phase4_native_channel"


class WorkOrderPeer(Agent):
    """Stands in for the work order system on the native path: an ordinary MASPY agent that
    authorizes a ticket with self.send(), as any agent on a plain Channel would."""

    # Two arguments, not one: MASPY hands a one-element tuple back as the bare value.
    @pl(gain, Goal("authorize", (Any, Any)))
    def authorize(self, src, data):
        incident_id, status = data
        self.send("coordinator", tell, Belief("ticket_confirmed", (incident_id, status)),
                  NATIVE_CHANNEL)

# urgency "high" because the in-house team is the standby resource and only high urgency
# dispatches it. What 4.4 and 4.5 discriminate is the external BELIEF (provider_available);
# urgency stays the same on both sides precisely so that it is not the test's variable.
TEST_INCIDENT = {"type": "branch_on_wire", "location": "test corner",
                 "urgency": "high"}


def _new_coordinator(name: str, channel):
    agent = IncidentCoordinator(name)
    Admin().connect_to([agent], [channel])
    Admin().start_agents([agent])
    Admin().start_event.set()
    time.sleep(0.4)
    return agent


# ─────────────────────────────────────────────────────────────────────────
# 4.4 — Plan discrimination test
# ─────────────────────────────────────────────────────────────────────────
def test_4_4(channel):
    print("\n=== 4.4 — Plan discrimination ===")
    results = {}

    # Scenario 1: same initial state, WITHOUT the external beliefs -> Plan B expected
    a1 = _new_coordinator("coord_without_beliefs", channel)
    a1.add(Goal("handle_incident", ("INC-T001", "high", TEST_INCIDENT)))
    time.sleep(1.0)
    results["without_beliefs"] = a1.last_decision
    a1.stop_cycle()

    # The goals carry "high" urgency because the in-house team is the standby resource:
    # only high urgency dispatches it. What 4.4 discriminates is still the external BELIEF
    # (provider_available), with the same urgency in both scenarios.

    # Scenario 2: same initial state, WITH the external belief -> Plan A expected. What
    # discriminates A from B here is exclusively the in-house team's availability, which
    # comes from SPADE.
    a2 = _new_coordinator("coord_with_beliefs", channel)
    a2.add(Belief("provider_available", ("team_1",), source="spade"))
    time.sleep(0.3)
    a2.add(Goal("handle_incident", ("INC-T002", "high", TEST_INCIDENT)))
    time.sleep(1.0)
    results["with_beliefs"] = a2.last_decision
    a2.stop_cycle()

    print("Result:", results)
    ok = results["without_beliefs"] == "B" and results["with_beliefs"] == "A"
    print("4.4:", "PASSED" if ok else "FAILED")
    return ok


# ─────────────────────────────────────────────────────────────────────────
# 4.5 — Swap test: same agent code, native channel vs ExternalChannel
# ─────────────────────────────────────────────────────────────────────────
def test_4_5(channel):
    print("\n=== 4.5 — Native channel vs ExternalChannel ===")

    # ONE single agent for both paths — it is what the criterion literally asks for ("the
    # same agent code, unchanged, over the native channel and over the ExternalChannel").
    # Besides being more faithful, it avoids a real problem found while running: two agents
    # with the same name on the same channel become "coordinator_1" and "coordinator_2", and
    # the route (with target="coordinator") always resolves to the first — delivering to an
    # agent already stopped, which made the test fail for a reason that was not its object.
    agent = _new_coordinator("coordinator", channel)
    agent.add(Belief("provider_available", ("team_1",), source="spade"))

    # The native path needs a second agent and a plain Channel. The coordinator joins it
    # without leaving the ExternalChannel: its own sends keep naming CHANNEL explicitly.
    native_channel = Channel(NATIVE_CHANNEL)
    peer = WorkOrderPeer("work_order_peer")
    Admin().connect_to([agent, peer], [native_channel])
    Admin().start_agents([peer])
    time.sleep(0.3)

    # This test delivers the same belief through both paths. The incidents are
    # registered first, so that the report has the data; the ticket the coordinator opens in
    # JaCaMo falls into "connection refused" (expected here, JaCaMo does not need to be up
    # for 4.5 — see the docstring). With 0.6s/1.0s the test failed on timing, not on
    # behaviour.
    agent.add(Belief("incident", ("INC-N01", TEST_INCIDENT)))
    agent.add(Belief("incident", ("INC-N02", TEST_INCIDENT)))
    time.sleep(1.5)

    # Path 1 — native channel: the peer's plan sends the belief with self.send() over the
    # plain Channel. The test only gives the peer its goal; it never touches the coordinator.
    peer.add(Goal("authorize", ("INC-N01", "authorized")))
    time.sleep(2.0)
    native_decision = agent.last_decision
    native_belief = agent.get(Belief("ticket_confirmed", ("INC-N01", Any)), ck_src=False)
    print("Through the native channel (Agent.send -> Channel):", native_decision,
          "| belief:", native_belief)

    # Path 2 — ExternalChannel: same belief, same agent, but arriving by HTTP POST and
    # translated by the Route.
    agent.last_decision = None
    time.sleep(0.3)

    resp = requests.post(
        f"http://localhost:{CHANNEL_PORT}/jacamo/ticket",
        json={"performative": "tell", "sender": "work_order_agent",
              "receiver": f"http://localhost:{CHANNEL_PORT}/jacamo/ticket",
              "content": 'ticket_status("INC-N02",authorized)', "msgId": "mid1"},
        timeout=5,
    )
    print("POST /jacamo/ticket ->", resp.status_code, resp.json())
    time.sleep(2.0)
    http_decision = agent.last_decision
    http_belief = agent.get(Belief("ticket_confirmed", ("INC-N02", Any)), ck_src=False)
    agent.stop_cycle()
    peer.stop_cycle()
    print("Through the ExternalChannel (HTTP POST):", http_decision, "| belief:", http_belief)

    # Same content on both paths (status "authorized"), and each source names who sent it:
    # the peer agent on the native path, the external sender on the HTTP path.
    same_content = (native_belief is not None and http_belief is not None
                    and native_belief.values[1] == http_belief.values[1] == "authorized")
    native_src = getattr(native_belief, "source", None)
    http_src = getattr(http_belief, "source", None)
    sources_ok = native_src == peer.my_name and http_src not in (None, "self", native_src)
    print(f"  content equal: {same_content}; source native={native_src}, http={http_src}")

    ok = native_decision == http_decision == "A" and same_content and sources_ok
    print("4.5:", "PASSED" if ok else "FAILED",
          f"(native={native_decision}, http={http_decision})")
    return ok


if __name__ == "__main__":
    channel = configure_channel()
    time.sleep(1.5)  # lets the channel's HTTP server come up before 4.5's POST
    try:
        ok_4_4 = test_4_4(channel)
        ok_4_5 = test_4_5(channel)
    finally:
        channel.stop()
    print("\n=== Summary ===")
    print("4.4:", "PASSED" if ok_4_4 else "FAILED")
    print("4.5:", "PASSED" if ok_4_5 else "FAILED")
