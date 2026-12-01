"""
field_team.py
=============
SPADE field team — Phase 4 (Plan A, D12/Section 5.4) of the experiment plan.

A different role from carriers_spade.py (Phase 3, the freight/WESAAC scenario — providers
negotiating through CFP): here SPADE represents an already-known field team, which announces
its availability to the MASPY coordinator (belief provider_available, the origin of Plan A)
and receives DIRECT delegation when the coordinator decides to dispatch without negotiating.

Scope of this round (author's decision, 2026-08-27): a single team, simple behaviour —
announces availability when it starts, receives the delegation, simulates the execution
(waits) and reports completion. No dynamic discovery nor multiple teams.

exp2_nativo (10/11/2026) — NATIVE messaging. The aiohttp server (POST /delegation) and the
aiohttp client (POST /spade/*) that the application had added were REMOVED. The team now
uses only SPADE's own API: ``self.send(Message)``, ``Template``, ``make_reply()`` and
metadata, over SPADE's own XMPP. The MASPY boundary reaches this agent through its XMPP
transport (Maspy/xmpp_transport.py), and tells the three kinds of report apart by the
metadata, through rules declared in the coordinator's boundary configuration:

    performative=refuse                          -> refusal (reply to the delegation)
    performative=inform, ontology=power_grid     -> completion (reply to the delegation:
                                                    make_reply() keeps its ontology and
                                                    conversation, i.e. the incident key)
    performative=inform, ontology=availability   -> availability announcement

SPADE's embedded XMPP server (see carriers_spade.py / docs/phase1-baseline.md for why) —
depends on no external account nor network. It is now also the transport, not only the
agent's lifecycle requirement.
"""

import asyncio
import os
import sys

import spade
from spade.agent import Agent
from spade.behaviour import CyclicBehaviour
from spade.message import Message
from spade.template import Template

if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

TEAM_NAME        = "team_alpha"

# The coordinator's XMPP identity: the account the MASPY boundary's XMPP transport logs in
# with. Configuration, like COORDINATOR_URL was.
COORDINATOR_JID  = os.environ.get("COORDINATOR_JID", "maspy@localhost")

# 25 s (it was 3 s) so there is a window to type the 2nd call while the 1st is running —
# that is how the refusal because the team is busy happens in the demonstration (D5). It is
# not a timing trick: the refusal is still decided by the team's real state; the time only
# gives the second call the chance to arrive while the first is being handled.
EXECUTION_TIME_S = int(os.environ.get("SPADE_EXECUTION_TIME_S", "25"))

# How often the team REAFFIRMS that it is free (soft state; see the original version for the
# 09/08 run that motivated it).
ANNOUNCE_INTERVAL_S = int(os.environ.get("SPADE_ANNOUNCE_INTERVAL_S", "30"))

# Account on SPADE's EMBEDDED XMPP server (localhost:5222, created automatically on the
# first login) — not an external service credential. Read from the environment, like
# GEMINI_API_KEY, so the repository carries no credential written in code.
def _local_secret(name: str, env: str) -> str:
    """exp2_nativo (S7): no password in the source. SPADE requires one for the agent's XMPP
    account; it comes from `env`, or from a random secret generated once and kept in
    ~/.maspy/secrets/<name>, outside the repository."""
    import secrets
    if os.environ.get(env):
        return os.environ[env]
    folder = os.path.join(os.path.expanduser("~"), ".maspy", "secrets")
    path = os.path.join(folder, name)
    if not os.path.exists(path):
        os.makedirs(folder, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(secrets.token_urlsafe(24))
    return open(path, encoding="utf-8").read().strip()


XMPP_PASSWORD = _local_secret("xmpp_spade_team", "SPADE_XMPP_PASSWORD")


def extract_field(content: str, field: str) -> str:
    """Reads a field from content in the k=v;k=v format used at the boundary (D1)."""
    for pair in (content or "").split(";"):
        if "=" in pair:
            key, value = pair.split("=", 1)
            if key.strip() == field:
                return value.strip()
    return ""


class FieldTeam(Agent):

    # The team's real state: which incident is being handled right now (None = free).
    # The refusal is decided FROM IT — the coordinator neither knows nor controls this
    # state, which is what characterizes the team's autonomy (D5).
    current_incident = None

    async def announce_availability(self, reaffirmation: bool = False):
        """Announces (or reaffirms) that the team is free — same fact, same message."""
        msg = Message(to=COORDINATOR_JID, body=TEAM_NAME)
        msg.set_metadata("performative", "inform")
        msg.set_metadata("ontology", "availability")
        await self.delegation.send(msg)
        if not reaffirmation:
            print(f"[{TEAM_NAME}] Availability announced to {COORDINATOR_JID}")

    async def reaffirm_availability(self):
        """Reaffirms availability while the team is free (never in the middle of a job)."""
        while True:
            await asyncio.sleep(ANNOUNCE_INTERVAL_S)
            if self.current_incident is None:
                await self.announce_availability(reaffirmation=True)

    class Delegation(CyclicBehaviour):
        """Receives the coordinator's delegation (performative=request)."""

        async def run(self):
            msg = await self.receive(timeout=5)
            if not msg:
                return
            team = self.agent
            content = msg.body or ""
            incident_id = extract_field(content, "incident_id") or msg.thread or "?"

            # One incident at a time: if it is already out in the field, it REFUSES (D5).
            if team.current_incident is not None:
                print(f"[{TEAM_NAME}] [{incident_id}] REFUSED - busy with "
                      f"{team.current_incident}")
                reply = msg.make_reply()
                reply.set_metadata("performative", "refuse")
                reply.body = (f"incident_id={incident_id};team={TEAM_NAME};"
                              f"reason=busy_with_{team.current_incident}")
                await self.send(reply)
                return

            team.current_incident = incident_id
            print(f"[{TEAM_NAME}] Delegation accepted [{incident_id}]: {content}")
            asyncio.create_task(team.execute(msg, incident_id))

    async def execute(self, delegation, incident_id):
        print(f"[{TEAM_NAME}] [{incident_id}] Executing (simulated, {EXECUTION_TIME_S}s)...")
        await asyncio.sleep(EXECUTION_TIME_S)
        print(f"[{TEAM_NAME}] [{incident_id}] Execution completed.")

        # A reply to the delegation: make_reply() keeps the conversation (the incident key,
        # D1) and the ontology. The domain key also stays in the content, as before.
        reply = delegation.make_reply()
        reply.set_metadata("performative", "inform")
        reply.body = f"incident_id={incident_id};team={TEAM_NAME};status=completed"
        await self.delegation.send(reply)
        print(f"[{TEAM_NAME}] [{incident_id}] Completion reported")

        self.current_incident = None
        await self.announce_availability()

    async def setup(self):
        print(f"[{TEAM_NAME}] Field team started (native SPADE messaging).")
        template = Template()
        template.set_metadata("performative", "request")
        self.delegation = self.Delegation()
        self.add_behaviour(self.delegation, template)

        await asyncio.sleep(1)
        await self.announce_availability()
        asyncio.create_task(self.reaffirm_availability())
        print(f"[{TEAM_NAME}] Reaffirming availability every "
              f"{ANNOUNCE_INTERVAL_S}s while free.")


# exp2_nativo (security gap S4). XMPP_SERVER=external: SPADE's documented default, an XMPP
# server of its own, with the server's certificate verified (verify_security=True; the CA
# to trust is configuration, SSL_CERT_FILE). XMPP_SERVER=embedded (current default): the
# embedded pyjabber, whose TLS keys ship with the package -- it encrypts but does not
# authenticate. The default stays embedded because against a standalone pyjabber 0.4.4
# SPADE's own client hangs on connect (direct TLS on the STARTTLS port; no retry), which
# SPADE gives no option to change. A production XMPP server is the way out (see RESULTADO).
EMBEDDED_SERVER = os.environ.get("XMPP_SERVER", "embedded") == "embedded"


async def main():
    agent = FieldTeam("team@localhost", XMPP_PASSWORD, verify_security=not EMBEDDED_SERVER)
    await agent.start(auto_register=True)
    while agent.is_alive():
        await asyncio.sleep(1)


if __name__ == "__main__":
    spade.run(main(), embedded_xmpp_server=EMBEDDED_SERVER)
