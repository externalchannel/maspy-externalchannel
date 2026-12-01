"""
incident_coordinator.py
=======================
MASPY coordinator agent — Phases 4 and 5 of the experiment plan (D2, D12, D3/D4).

MASPY now coordinates (D2), instead of executing at the end of the chain (Section 1.2/1.3 of
the plan). This single agent implements the deliberative pattern of D12/Section 5.4: two
plans for the same goal, discriminated by a belief whose origin is another platform.

There are THREE BRANCHING points in this agent's reasoning, and none of them is an `if` in a
plan body — in all of them, what chooses is MASPY's plan selection, based on beliefs coming
from outside.

"Branching", rather than "decision", is deliberate. A change of belief or goal produces an
event; the compatible plans are retrieved; the first whose context is satisfied is selected
and forms an intention. What is described below are points where that cycle forks, not
deliberations in the strong sense.

  1. proceed or stop, IN THE FACE OF the authorization received (D6) —
     Belief("ticket_confirmed", (Id, "authorized")) [origin: JaCaMo, work order system].
     **The decision to authorize is not MASPY's**: the organization takes it, from the state
     of the Moise model. What this agent does is branch on the result — with authorization,
     the handling goal comes into existence; without it, the incident stays waiting (see
     _hold_on_denial). Describing this as "authorize or deny" would make the coordinator look
     like it duplicates a rule that belongs to the organization, which is precisely what this
     design avoids.

  2. Plan A x Plan B (D12), for the SAME goal — which is a Goal, not an intention: the
     intention only exists when an applicable plan is selected to handle it.

     Plan A — Belief("provider_available") [origin: SPADE, via ExternalChannel]
             -> dispatches the field team directly (Spade/field_team.py), simplified scope:
                a single fixed team (same criterion as Phase 5 for JADE)

     Plan B — without that belief (fallback)
             -> discovers and negotiates through Contract Net with JADE (Phase 5, simplified
                scope: no counter-proposal, a single provider — see docs/phase5-jade.md)

  3. re-deliberate (D5) — Belief("service_refused_spade") [origin: SPADE] or
     Belief("no_reply") [origin: the boundary itself, D3]. The coordinator drops the belief
     that supported Plan A and re-posts the same goal; with the world changed, plan
     selection picks the other path on its own.

Phase 6 (6.2/6.4, D10): the call may arrive as free text, via terminal_input.py (P0) ->
route /call -> Belief("call_text") -> gemini_adapter.structure_incident() ->
Belief("incident") — the same entry point to D12's deliberation, only now fed by a generic
external service (D10), not by already-structured JSON.

**Zero boundary protocol identifiers in the agent class** (Phase 4 acceptance criterion) —
the agent only knows MASPY's native Belief/Goal/send(). In both directions:

  - inbound: HTTP routes become Beliefs (ExternalChannel.route), never a performative as a
    string;
  - outbound: external destinations are addressed by NAME in the native self.send()
    (ExternalChannel.destination), never by URL nor by a FIPAMessage built in the plan.

The translation (Act -> performative, Belief/Goal -> content, name -> URL) happens entirely
at the boundary: in configure_channel() for the configuration, in the ExternalChannel for the
execution, and in the JADE bridge (Jade/src/power_grid/JadeBridge.java) on the other side.

Consolidated report (the Phase 6 mission): every plan/belief that arrives records its
contribution in self.reports; on completion (JADE or SPADE), _print_report() puts it all
together — what each MAS did to handle the incident.
"""

import os
import re
import socket

from maspy import Admin, Agent, Belief, Goal, Any, pl, gain, achieve, tell
from external_channel import ExternalChannel, LANGUAGE_JASON, LANGUAGE_KV
from xmpp_transport import XmppTransport, local_secret, ensure_local_ca   # exp2_nativo: SPADE over XMPP
from fipa_mtp_transport import FipaMtpTransport   # exp2_nativo: JADE over HTTP-MTP
from gemini_adapter import structure_incident, GeminiUnavailableError

CHANNEL_PORT  = 9200
CHANNEL       = "coordinator_channel"

# Logical names of the destinations — the agent addresses them by these names; the URL, the
# performative and the profile live in the boundary configuration, in configure_channel().
JADE_DESTINATION       = "jade_provider"
# exp2_nativo: the coordinator answers the provider's proposal itself (see
# receive_jade_proposal). Destination names, like the others; what they become on the wire
# is declared in configure_channel().
JADE_AWARD_DESTINATION   = "jade_award"
JADE_DECLINE_DESTINATION = "jade_decline"
# Proposal decision (author's decision, 2026-11-11): the coordinator ACCEPTS every proposal --
# the behaviour of the qualification, where JadeBridge accepted the first proposal inside JADE;
# here the agent decides. MARKET_BUDGET is NOT part of the experiment: when set in the
# environment it turns on a cost ceiling, only so that the reject path (reject-proposal) can be
# exercised in tests (live_jade.py reject).
_budget = os.environ.get("MARKET_BUDGET")
MARKET_BUDGET = float(_budget) if _budget else None
# exp2_nativo: JADE is reached through its own HTTP-MTP and SPADE through its own XMPP. The
# environment switches back to the old HTTP bridges were removed (A5): the offline batteries
# now use stand-ins that speak the native transports (native_peers.py).
# S3: mutual TLS on the HTTP-MTP by default (JADE_MTP_SECURE=0 goes back to plain HTTP).
# The channel's certificate comes from ~/.maspy/mtp_ca (security/setup_mtp_tls.py).
JADE_MTP_SECURE = os.environ.get("JADE_MTP_SECURE", "1") == "1"
_MTP_CA = os.path.join(os.path.expanduser("~"), ".maspy", "mtp_ca")
JADE_MTP_TLS = ({"cert": os.path.join(_MTP_CA, "maspy_cert.pem"),
                 "key": os.path.join(_MTP_CA, "maspy_key.pem"),
                 "ca": os.path.join(_MTP_CA, "ca_cert.pem")} if JADE_MTP_SECURE else None)
JADE_MTP_URL = os.environ.get("JADE_MTP_URL", ("fipa+https://127.0.0.1:7778/acc" if JADE_MTP_SECURE
                                               else "fipa+http://127.0.0.1:7778/acc"))
FIELD_TEAM_DESTINATION = "field_team"
WORK_ORDER_DESTINATION = "work_order_system"   # work order system (JaCaMo)

WORK_ORDER_JASON_AGENT = "work_order_agent"    # name of the Jason agent that handles tickets

# The levels the Gemini schema declares. The handling plans discriminate by literal and are
# EXHAUSTIVE over this set -- which is why it lives here, next to the other configuration
# constants, and not hidden inside a plan.
URGENCIES = ("low", "medium", "high")

# The statuses the work order system returns (work_order.asl, calls to work_order.confirm).
# Same criterion as URGENCIES: one plan per literal, and the route reduces any other value
# to "unrecognized" (see transform_work_order_confirmation).
WORK_ORDER_STATUSES = ("authorized", "denied_no_qualified_electrician",
                       "failed_to_open_work_order")

# Reply deadlines (D3). Sized by the SERVICE time, not the network's: SPADE's "reply" is the
# completion of the job, which takes the time of the work (~25 s simulated); JADE's is the
# auction proposal, which is almost immediate. What these deadlines really catch is the
# destination that never answers — a platform that is down —, in which case the incident
# would be left hanging in silence.
FIELD_TEAM_DEADLINE_S = float(os.environ.get("FIELD_TEAM_DEADLINE_S", "60"))
JADE_DEADLINE_S       = float(os.environ.get("JADE_DEADLINE_S", "20"))
WORK_ORDER_DEADLINE_S = float(os.environ.get("WORK_ORDER_DEADLINE_S", "20"))


def _detect_local_ip() -> str:
    """The machine's IP on the current network — the same mechanism used in
    carriers_spade.py (the IP changes with the network; see docs/phase1-baseline.md).
    Set JACAMO_IP in the environment to pin a value instead of detecting it."""
    if os.environ.get("JACAMO_IP"):
        return os.environ["JACAMO_IP"]
    # exp2_nativo (interoperability gap I6): the SAME choice jacamo-rest makes for itself
    # (InetAddress.getLocalHost(): the machine's name, resolved). The old detection -- the
    # source address of a route to 8.8.8.8 -- answered 127.0.0.1 with no network and could
    # pick another interface, while jacamo-rest kept publishing on this one.
    try:
        return socket.gethostbyname(socket.gethostname())
    except OSError:
        return "127.0.0.1"


class IncidentCoordinator(Agent):

    def __init__(self, name: str = "coordinator"):
        super().__init__(name)
        self.last_decision: str | None = None  # exposed for the 4.4/4.5 tests
        # Teams whose availability has already been announced on screen — see
        # receive_spade_availability. It does not replace the belief: it is only anti-noise.
        self._announced_teams: set[str] = set()
        # One report PER incident (D1/D5): with simultaneous calls, a single dict would be
        # overwritten by the next call before the first one closed.
        self.reports: dict[str, dict] = {}
        self._incident_seq = 0

    def _new_incident_id(self) -> str:
        """Generates the incident identifier.

        It is born here, and only after Gemini, because this is the point where the
        incident starts to exist as an understood fact: before interpretation there was only
        text the coordinator did not understand. A short, readable format (INC-0001) instead
        of a UUID, so that correlation can be followed in the demonstration log.
        """
        self._incident_seq += 1
        return f"INC-{self._incident_seq:04d}"

    def _urgency(self, incident, incident_id: str = "") -> str:
        """The urgency assigned by Gemini, NORMALIZED to the known set.

        It goes into the goal's VALUE, and not into a separate belief, because that is how it
        can be matched by LITERAL in the plan trigger. A belief `urgency(Id, Level)` in the
        context would not do: MASPY's `_retrieve_context` does not unify the goal's Id with
        the belief's, so with two simultaneous calls one call's plan would match the other's
        urgency — the same reason that brought down the original D4.

        **Why normalize.** The handling plans discriminate by literal, and are exhaustive
        over these three values. A value outside the set would match no plan and the goal
        would go unhandled, silently — worse than any explicit choice. The schema Gemini
        fills in declares the enum, but relying on that would mean trusting the external
        service to keep the plans exhaustive. An unknown value becomes "medium" and the
        deviation is recorded in the report.

        **Since D13 this branch is a safety net, not a live path.** A missing or out-of-enum
        urgency already is a structural inconsistency, caught at the boundary by
        `structural_inconsistencies`, and the incident arrives here with "medium". The
        normalization stays because its reason has not changed: the plans are exhaustive
        over these three values, and relying on any earlier stage to guarantee that would
        mean trusting it never fails.
        """
        raw = (incident.get("urgency") if isinstance(incident, dict) else None)
        raw = str(raw) if raw is not None else ""
        if raw in URGENCIES:
            return raw
        if raw and incident_id:
            self._report(incident_id)["events"].append(
                f"Coordinator: urgency '{raw}' outside the known set, "
                f"treated as medium"
            )
            self.print(
                f"[{incident_id}] unknown urgency '{raw}' -> treated as medium."
            )
        return "medium"

    def _report(self, incident_id: str) -> dict:
        return self.reports.setdefault(
            incident_id, {"incident": None, "events": []}
        )

    # Plan A — declared first: precedence over Plan B when both would be applicable
    # (selection by declaration order, verified empirically).
    #
    # THE DOMAIN RULE: the in-house team is the STANDBY resource, and it is reserved for
    # what is urgent. An incident of medium or low urgency does not occupy it — it goes to
    # the market, even with the team free. Without this, the `urgency` Gemini extracts (D10)
    # decorated the report and changed nothing: the experiment said "the LLM structures the
    # call" and the structure took part in no decision at all.
    #
    # Urgency is matched by LITERAL in the trigger, the same way as "authorized" in
    # ticket_confirmed. It is not an `if` in the body: what chooses the plan is still MASPY's
    # selection.
    #
    # THE FOUR PLANS ARE MUTUALLY EXCLUSIVE AND EXHAUSTIVE. Until 09/09 there were two, and
    # the second had an `(Any, Any, Any)` trigger with no context — that is, whenever the
    # first was applicable the second was too, and what decided was the DECLARATION ORDER.
    # Verified by swapping the order in a copy: the same state (high urgency + team
    # available) then chose Plan B. Declaration order as an implicit policy is fragile and
    # indefensible.
    #
    # Now the partition is explicit, over (urgency × availability):
    #
    #   high   + provider_available   -> Plan A   (standby team)
    #   high   + ~provider_available  -> Plan B   (no standby available)
    #   medium                        -> Plan B   (does not occupy the standby)
    #   low                           -> Plan B   (does not occupy the standby)
    #
    # Exclusivity comes from the NEGATED context (`~Belief`), which MASPY supports, and
    # exhaustiveness comes from `_urgency()` normalizing any unknown value.
    # `check_exclusivity.py` proves both — including that reordering the declarations
    # changes no result at all.
    # WATCH the context format: a list with a SINGLE Belief breaks silently in MASPY
    # 2026.05.13 — neither the plan nor the fallback fires (reduce(and_, [b]) returns the
    # Belief itself, and _retrieve_context does not handle that case). With two or more
    # items it works; with one item, pass the BARE Belief, outside the list — which is
    # exactly the case here. Verified live while designing D5.
    # See docs/authorized-flow-decisions.md.
    #
    # The context lost `action_enabled` in D6's unification: that belief came from the
    # JacamoRestPoller, which read the `enabled` of a goal of Phase 2's FIXED scheme
    # "scheme1". Now there is one scheme PER INCIDENT ("sch_INC-0001"), so that name no
    # longer exists and the belief would never arrive — every call would fall into Plan B
    # silently. The organizational condition did not disappear: it moved up to BEFORE the
    # goal, and it is now per incident (ticket_confirmed(Id,"authorized")), derived from the
    # group's formationStatus. Without authorization there is no goal to deliberate on.
    @pl(
        gain,
        Goal("handle_incident", (Any, "high", Any)),
        context=Belief("provider_available", (Any,)),
    )
    def plan_a_standby_team(self, src, data, provider):
        incident_id, urgency, incident = data
        self.last_decision = "A"
        rep = self._report(incident_id)
        rep["plan"] = "A - direct dispatch (SPADE)"
        rep["events"].append(f"SPADE: provider_available({provider})")
        self.print(
            f"[{incident_id}][Plan A] urgency {urgency} + "
            f"provider_available({provider}) -> dispatching the standby team. "
            f"Incident: {incident}"
        )
        # MASPY's native API — the same send() that would talk to a local agent.
        self.send(FIELD_TEAM_DESTINATION, achieve,
                  Goal("handle_incident", (incident_id, urgency, incident)),
                  CHANNEL)

    # High urgency WITHOUT a standby team. The context is the exact negation of Plan A's,
    # not the absence of a context — that is what makes them mutually exclusive.
    @pl(
        gain,
        Goal("handle_incident", (Any, "high", Any)),
        context=~Belief("provider_available", (Any,)),
    )
    def plan_b_high_without_standby(self, src, data):
        self._negotiate_on_market(data, "standby team unavailable")

    # Medium and low urgency do not occupy the standby team, whether it is free or not.
    # Two plans instead of one with `urgency in (...)`: the discrimination has to be in the
    # TRIGGER, so that MASPY's plan selection is what chooses, not the body.
    @pl(gain, Goal("handle_incident", (Any, "medium", Any)))
    def plan_b_medium_urgency(self, src, data):
        self._negotiate_on_market(data, "medium urgency does not occupy the standby team")

    @pl(gain, Goal("handle_incident", (Any, "low", Any)))
    def plan_b_low_urgency(self, src, data):
        self._negotiate_on_market(data, "low urgency does not occupy the standby team")

    def _negotiate_on_market(self, data, reason: str) -> None:
        """Body shared by the three paths that go to the market.

        It is not a decision point: when this method runs, the choice has already been made
        by plan selection. It exists so the three plans do not duplicate the send — what
        changes between them is the JUSTIFICATION, and it arrives ready.
        """
        incident_id, urgency, incident = data
        self.last_decision = "B"
        rep = self._report(incident_id)
        rep["plan"] = "B - discovery and negotiation (JADE)"
        rep["events"].append(f"Coordinator: {reason}, negotiating via JADE")
        self.print(
            f"[{incident_id}][Plan B] {reason} -> discovering and negotiating via JADE. "
            f"Incident: {incident}"
        )
        # The same native call as Plan A, the same Goal — only the destination changes.
        # That it becomes a Contract Net `cfp` (and not a `request`) is the boundary's
        # decision, declared in configure_channel(), not the agent's.
        self.send(JADE_DESTINATION, achieve,
                  Goal("handle_incident", (incident_id, urgency, incident)),
                  CHANNEL)

    # Receives the free-text call (P0, via terminal_input.py) and structures it through
    # Gemini (D10) — a generic external service, with no part in deliberation (Section 2.1
    # of the plan). The result becomes the same Belief("incident") that triggers
    # deliberation, whether the origin was free text or already-structured JSON.
    @pl(gain, Belief("call_text", (Any,)))
    def receive_call_text(self, src, text):
        self.print(f"[LLM] Call received from {src}, structuring via Gemini: {text!r}")
        try:
            structured = structure_incident(text)
        except GeminiUnavailableError as e:
            # Without this the call evaporates: the operator got a 202 from the boundary and
            # would never know nothing happened. The call EXISTED, so it gets an identity and
            # an explicit outcome — the same criterion as D3, where a missing reply becomes a
            # declared fact instead of silence. It really happened in the 09/05 run, with
            # Gemini exceeding the read timeout.
            incident_id = self._new_incident_id()
            rep = self._report(incident_id)
            rep["incident"] = {"original_text": text}
            rep["plan"] = "none - the call could not be structured"
            rep["events"].append(f"Gemini: unavailable - {e}")
            self.print(f"[{incident_id}][LLM] ERROR structuring the call: {e}")
            self._print_report(incident_id)
            return
        self.print(f"[LLM] Structured incident: {structured}")
        self.add(Belief("incident_received",
                        (structured, incident_literal(structured)),
                        source="gemini"))

    # Incident registration (D1): this is where it gets its identity. The two inbound paths
    # — free text interpreted by Gemini and JSON already structured through the /incident
    # route — converge at this single point, so that the identifier has a single origin and
    # never comes from outside.
    #
    # The "yes"/"no"/"review" literal in the trigger is the same mechanism as
    # `ticket_confirmed`: what discriminates is PLAN SELECTION, not an `if` in the body. The
    # translation from the external structure to the literal is decoding, and it lives
    # outside the agent — in `incident_literal`, next to the other boundary transformations.
    @pl(gain, Belief("incident_received", (Any, "yes")))
    def register_incident(self, src, data):
        incident_data, _ = data
        incident_id = self._new_incident_id()
        self.print(f"Incident registered as {incident_id} (origin: {src})")
        self.add(Belief("incident", (incident_id, incident_data)))

    # The structure received CONTRADICTS itself (D13). It cannot be treated as an incident
    # nor as a non-incident: both readings bet on a field the other one denies.
    #
    # The outcome is neither to discard nor to act as if nothing were wrong: the incident
    # **follows the normal flow** — opens a ticket, seeks the organization's authorization,
    # gets handled —, but with its urgency **downgraded to medium**. That is: an
    # inconsistent structure never ties up the standby team, which is the scarce resource,
    # and never disappears.
    #
    # Why downgrade instead of blocking: the error to avoid is immobilizing the emergency
    # team on a call that may not even exist. Downgrading keeps handling through the market,
    # which is the path for everything that is not an emergency — failing VISIBLY, neither
    # open nor closed.
    #
    # The downgrade happens HERE, in a plan of its own selected by literal, and not as an
    # `if` inside `_urgency`. It is an explicit repair at registration, not a conditional
    # in the deliberation.
    @pl(gain, Belief("incident_received", (Any, "review")))
    def register_incident_for_review(self, src, data):
        incident_data, _ = data
        incident_id = self._new_incident_id()
        rep = self._report(incident_id)
        found = structural_inconsistencies(incident_data)
        for f in found:
            rep["events"].append(f"Coordinator: inconsistent structure - {f}")
        rep["events"].append(
            "Coordinator: urgency downgraded to medium - an inconsistent structure does "
            "not tie up the standby team"
        )
        self.print(
            f"[{incident_id}] INCONSISTENT STRUCTURE ({'; '.join(found)}) - "
            f"proceeds as medium, without dispatching the standby team."
        )
        repaired = dict(incident_data)
        repaired["urgency"] = "medium"
        self.add(Belief("incident", (incident_id, repaired)))

    # The message does not report a power-grid incident. No ticket is opened in the work
    # order system, no team is dispatched, no auction takes place.
    #
    # This plan exists because of a 09/09 measurement: without it, a greeting, a compliment,
    # a billing complaint, a nonsense text and an EMPTY STRING became five work orders and
    # five auctions in JADE. The demonstration script never showed that because its three
    # texts are all real incidents — the refusal path did not exist, so no test that
    # followed the script could have found it.
    #
    # The message gets an identity and an explicit outcome even when refused, by the same
    # criterion as D3 and the unavailable Gemini: whoever sent it got a 202 from the boundary
    # and needs to be able to know what happened. Discarding silently would trade one error
    # for another.
    @pl(gain, Belief("incident_received", (Any, "no")))
    def discard_non_incident(self, src, data):
        incident_data, _ = data
        incident_id = self._new_incident_id()
        rep = self._report(incident_id)
        rep["incident"] = incident_data
        rep["plan"] = "none - the message does not report a power-grid incident"
        rep["events"].append(f"LLM: is_incident=false (origin: {src})")
        self.print(f"[{incident_id}] NOT a power-grid incident "
                   f"(origin: {src}) - no ticket will be opened.")
        self._print_report(incident_id)

    # The registered incident does NOT become a goal right away: first a ticket must be
    # opened in the work order system and authorization obtained. Who can answer whether the
    # intervention may start is the organization (is there a qualified electrician? is the
    # step released?), and neither the in-house team nor the market knows that.
    @pl(gain, Belief("incident", (Any, Any)))
    def receive_incident(self, src, data):
        incident_id, incident_data = data
        self.print(f"[{incident_id}] Opening a ticket in the work order system...")
        rep = self._report(incident_id)
        rep["incident"] = incident_data

        # Without an address, the team has nowhere to go. This does NOT block nor downgrade
        # the incident, and the omission is deliberate: in the 09/09 and 09/11 runs, what came
        # without a `location` was precisely the emergency — "transformer on fire", "a truck
        # tore down the wires". Holding them would trade an operational problem for a risk to
        # life. What changes is that the report now says so, instead of the dispatch going on
        # as if the address existed.
        if isinstance(incident_data, dict) and not str(
                incident_data.get("location", "") or "").strip():
            rep["events"].append(
                "Coordinator: no location - the address must be confirmed with the reporter"
            )
            self.print(f"[{incident_id}] NO LOCATION: the ticket proceeds, but the address "
                       f"must be confirmed before dispatching a team to the field.")

        self.send(WORK_ORDER_DESTINATION, achieve,
                  Goal("new_ticket", (incident_id, incident_data)), CHANNEL)

    # Authorized: now the goal exists, and D12's deliberation happens.
    # The "authorized" literal in the trigger makes plan selection discriminate
    # authorization from denial — no `if` in the body, same criterion as Plan A/B.
    @pl(gain, Belief("ticket_confirmed", (Any, "authorized")))
    def receive_authorization(self, src, data):
        incident_id, _ = data
        rep = self._report(incident_id)
        rep["events"].append("JaCaMo: ticket authorized (well-formed group)")
        self.print(f"[{incident_id}] Authorized by {src} -> deliberating on the handling.")
        # If this incident was held for lack of authorization, the pending commitment ends
        # here. It is the case of the ticket the work order system denied and later
        # reassessed on its own, once the group became well formed.
        # has(), and not get(): MASPY's get() PRINTS "Does not contain Belief like ..." when
        # it finds nothing, and most incidents were NEVER pending — the 09/08 22:27 run
        # filled the log with that warning for INC-0002 and INC-0003. The same slip had
        # already happened in the refusal plan.
        if self.has(Belief("incident_pending", (incident_id,))):
            self.rm(Belief("incident_pending", (incident_id,)))
            rep["events"].append(
                "JaCaMo: pending ticket reassessed by the organization"
            )
            self.print(
                f"[{incident_id}] Resuming an incident that was waiting for authorization."
            )

        incident = rep.get("incident")
        urgency = self._urgency(incident, incident_id)
        # Recorded HERE, and not inside the plans: a refused incident goes through Plan A
        # and then through B, and each of them noting the urgency made the report repeat
        # "LLM: urgency high" twice. Urgency is a fact of the incident, not of each attempt.
        rep["events"].append(f"LLM: urgency {urgency}")
        self.add(Goal("handle_incident", (incident_id, urgency, incident)))

    # Any other status is a refusal by the organization: without authorization there is no
    # handling, neither by the in-house team nor by the market.
    #
    # The incident does NOT close here. It used to, until 09/08, and that was unrealistic: a
    # branch touching the wiring does not stop existing because nobody came on shift — the
    # ticket simply vanished. Now the coordinator keeps the commitment open, and the work
    # order system keeps the ticket in its own queue. When the organization reassesses and
    # authorizes, the SAME `ticket_confirmed(Id,"authorized")` arrives and the authorization
    # plan fires with nothing new on this side.
    #
    # Each end keeps state about ITS OWN responsibility: the work order system about the
    # ticket, the coordinator about the incident it is coordinating.
    #
    # ONE PLAN PER STATUS, and not an `(Any, Any)` trigger. Until 09/21 the denial was
    # `(Any, Any)`, which also matches "authorized": both plans were applicable to the
    # authorization, and what decided was the DECLARATION ORDER -- the same defect already
    # fixed in the handling plans. Now the triggers are disjoint literals, and
    # exhaustiveness comes from the route: `transform_work_order_confirmation` reduces any
    # status outside WORK_ORDER_STATUSES to "unrecognized". Verified in
    # check_exclusivity.py (part C).
    @pl(gain, Belief("ticket_confirmed", (Any, "denied_no_qualified_electrician")))
    def receive_denial_no_electrician(self, src, data):
        self._hold_on_denial(src, data)

    @pl(gain, Belief("ticket_confirmed", (Any, "failed_to_open_work_order")))
    def receive_denial_work_order_failure(self, src, data):
        self._hold_on_denial(src, data)

    @pl(gain, Belief("ticket_confirmed", (Any, "unrecognized")))
    def receive_unrecognized_status(self, src, data):
        self._hold_on_denial(src, data)

    def _hold_on_denial(self, src, data):
        """Common body of the denials. It is not a decision point: when it runs, plan
        selection has already chosen -- what changes between the three plans is only the
        status."""
        incident_id, status = data
        rep = self._report(incident_id)
        rep["plan"] = "waiting for the organization's authorization"
        rep["events"].append(f"JaCaMo: ticket DENIED - {status}")
        self.print(
            f"[{incident_id}] DENIED by {src}: {status}. "
            f"The incident was NOT closed: it waits for authorization."
        )
        # The belief makes the pending commitment visible in the agent's base, and not only
        # in a Python dictionary: it is what answers "what does this coordinator still owe?".
        #
        # Source `self`, and not the sender of the denial: what JaCaMo asserted was the
        # DENIAL; the commitment not to drop the incident is the coordinator's. Besides being
        # more correct, it is what allows querying it with has() later — MASPY's has() only
        # matches beliefs of its own source (verified: with another source it returns False).
        self.add(Belief("incident_pending", (incident_id,)))

    # Receives the JADE provider's proposal (origin: performative propose).
    #
    # exp2_nativo (10/11/2026): the COORDINATOR decides. With the bridge, the
    # ContractNetInitiator inside JADE accepted every proposal on its own and this belief was
    # only informative -- the domain decision of the JADE leg lived in glue code, not in the
    # BDI agent. Without the bridge, the proposal reaches this plan through the boundary and
    # the answer is the agent's: accept when the cost fits the market budget, decline
    # otherwise. The answer is sent with the native self.send() to a destination NAME; that
    # it becomes accept-proposal / reject-proposal, and which message it replies to, is the
    # boundary's business (configure_channel). The budget rule is a placeholder domain rule
    # for the author to define; its default keeps the old behaviour (every proposal of the
    # scenario fits).
    @pl(gain, Belief("jade_proposal", (Any, Any, Any, Any)))
    def receive_jade_proposal(self, src, data):
        incident_id, team, cost, eta_min = data
        rep = self._report(incident_id)
        rep["events"].append(f"JADE: proposal from {team} (cost={cost}, eta_min={eta_min})")
        self.print(
            f"[{incident_id}][JADE] Proposal from {src}: team={team} "
            f"cost={cost} eta_min={eta_min}"
        )
        if MARKET_BUDGET is None or cost <= MARKET_BUDGET:
            rep["events"].append(
                "Coordinator: proposal ACCEPTED" if MARKET_BUDGET is None else
                f"Coordinator: proposal ACCEPTED (cost {cost} within test budget {MARKET_BUDGET})")
            self.print(f"[{incident_id}][JADE] Accepting the proposal of {team}.")
            self.send(JADE_AWARD_DESTINATION, tell,
                      Belief("proposal_accepted", (incident_id, team)), CHANNEL)
        else:
            rep["events"].append(
                f"Coordinator: proposal DECLINED (cost {cost} above test budget {MARKET_BUDGET})")
            self.print(f"[{incident_id}][JADE] Declining the proposal of {team}: "
                       f"cost {cost} above test budget {MARKET_BUDGET}.")
            self.send(JADE_DECLINE_DESTINATION, tell,
                      Belief("proposal_declined", (incident_id, team)), CHANNEL)
            self._print_report(incident_id)

    @pl(gain, Belief("service_completed_jade", (Any, Any)))
    def receive_jade_completion(self, src, data):
        incident_id, team = data
        self._report(incident_id)["events"].append(
            f"JADE: team {team} completed the job"
        )
        self.print(
            f"[{incident_id}][JADE] Job completed by team {team} (via {src})."
        )
        self._print_report(incident_id)

    @pl(gain, Belief("service_failed_jade", (Any, Any)))
    def receive_jade_failure(self, src, data):
        incident_id, reason = data
        self._report(incident_id)["events"].append(f"JADE: failure - {reason}")
        self.print(f"[{incident_id}][JADE] Job failed: {reason} (via {src}).")
        self._print_report(incident_id)

    # Availability announcement of the field team (Plan A, origin: SPADE) — it is the belief
    # that discriminates Plan A in D12.
    @pl(gain, Belief("provider_available", (Any,)))
    def receive_spade_availability(self, src, team):
        # The team REAFFIRMS its availability periodically (soft state), and MASPY re-fires
        # the plan on every `add`, even when the belief already existed — verified: four
        # identical adds leave ONE instance in the base and fire FOUR times. Speaking on
        # screen at every reaffirmation would drown the demonstration log, so only news is
        # announced. The BELIEF is re-posted anyway — it is what Plan A consults, and it is
        # why a restarted coordinator recovers on its own.
        if team in self._announced_teams:
            return
        self._announced_teams.add(team)
        self.print(f"[SPADE] Team available: {team} (via {src}).")

    # Refusal by the in-house team (D5). The coordinator does not force it: it acknowledges
    # that in-house capacity has run out, DROPS the belief that supported Plan A and
    # re-posts the SAME goal. With the world changed, MASPY's plan selection picks the other
    # path on its own — there is no `if` deciding the branch here (D12).
    @pl(gain, Belief("service_refused_spade", (Any, Any)))
    def receive_spade_refusal(self, src, data):
        incident_id, reason = data
        rep = self._report(incident_id)
        rep["events"].append(f"SPADE: refused the job - {reason}")
        self.print(
            f"[{incident_id}][SPADE] Team refused ({reason}) -> re-deliberating."
        )

        available = self.get(Belief("provider_available", (Any,)))
        if available:
            # The team is no longer available; when it reaffirms, that becomes news again.
            # Without this, its return to shift would pass silently.
            values = available.values
            self._announced_teams.discard(
                values if isinstance(values, str) else values[0]
            )
            self.rm(available)

        incident = rep.get("incident")
        goal = Goal("handle_incident",
                    (incident_id, self._urgency(incident), incident))
        # When the refusal arrives, the goal has usually ALREADY been consumed by the plan
        # that dispatched it, and the unconditional rm made MASPY print "Data_Type Goal ... is
        # not available to be removed" in the middle of the demonstration. It only removes it
        # if it is still there — the case where the refusal arrives before the plan finishes.
        #
        # has(), and not get(): MASPY's get() PRINTS "Does not contain Goal like ..." when it
        # finds nothing, unless the caller is in a closed list of the framework's own
        # functions (agent.py:1028) — has() is on it. The first version of this guard used
        # get() and only swapped one piece of screen noise for another.
        if self.has(goal):
            self.rm(goal)
        self.add(goal)

    @pl(gain, Belief("service_completed_spade", (Any, Any)))
    def receive_spade_completion(self, src, data):
        incident_id, team = data
        self._report(incident_id)["events"].append(
            f"SPADE: team {team} completed the job"
        )
        self.print(
            f"[{incident_id}][SPADE] Job completed by team {team} (via {src})."
        )
        self._print_report(incident_id)

    # The reply that did not come (D3). The boundary only notes its absence; the policy is
    # here. If what failed was the in-house team, there is still someone to turn to — drop
    # the availability and re-post the goal, as with the explicit refusal. If what failed
    # was JADE, there is nobody to turn to: close the report declaring the incident not
    # handled, instead of leaving it hanging in silence.
    @pl(gain, Belief("no_reply", (Any, Any)))
    def receive_no_reply(self, src, data):
        incident_id, destination = data
        rep = self._report(incident_id)
        rep["events"].append(f"Coordinator: {destination} did not reply in time")
        self.print(f"[{incident_id}] No reply from {destination}.")

        if destination == FIELD_TEAM_DESTINATION:
            available = self.get(Belief("provider_available", (Any,)))
            if available:
                self.rm(available)
            goal = Goal("handle_incident",
                        (incident_id, self._urgency(rep.get("incident")),
                         rep.get("incident")))
            self.rm(goal)
            self.add(goal)
        elif destination == WORK_ORDER_DESTINATION:
            # Without authorization there is nobody to turn to: it is not a case of switching
            # providers, it is a case of there being no permission to intervene.
            rep["plan"] = "none - the work order system did not reply"
            self._print_report(incident_id)
        else:
            rep["plan"] = rep.get("plan", "(not recorded)") + " - no outcome"
            self._print_report(incident_id)

    def _print_report(self, incident_id: str):
        """Consolidated report — the Phase 6 mission: each MAS reporting what it did to
        handle the incident. It puts together what JaCaMo, SPADE and/or JADE contributed.

        Per incident (D1): with simultaneous calls, each one closes its own."""
        rep = self._report(incident_id)
        self.print("=" * 55)
        self.print(f"FINAL HANDLING REPORT - {incident_id}")
        self.print(f"  Incident   : {rep.get('incident')}")
        self.print(f"  Plan       : {rep.get('plan', '(not recorded)')}")
        self.print("  Actions per MAS:")
        for event in rep.get("events", []):
            self.print(f"    - {event}")
        self.print("=" * 55)


def _kv_content(payload: dict) -> dict:
    """The JADE ACLMessage content arrives as a 'k=v;k=v' string (not JSON) — parsed here,
    at the boundary, not in the agent."""
    content = payload.get("content", "") or ""
    pairs: dict = {}
    for pair in content.split(";"):
        if "=" in pair:
            key, value = pair.split("=", 1)
            pairs[key.strip()] = value.strip()
    return pairs


def _incident_id(kv: dict, payload: dict) -> str:
    """Domain key of the received message (D1).

    Order: the `content` is authoritative (it is where domain data travels); the envelope's
    `conversation_id` is the fallback, because the boundary mirrors it on the way out.
    Tolerant to its absence — while SPADE and JADE did not yet echo the key, the message
    arrived with "?" instead of bringing the route down.
    """
    return kv.get("incident_id") or payload.get("conversation_id") or "?"


def transform_proposal(payload: dict) -> tuple:
    kv = _kv_content(payload)
    return (_incident_id(kv, payload), kv.get("team", "?"),
            float(kv.get("cost", 0)), int(kv.get("eta_min", 0)))


def transform_completed(payload: dict) -> tuple:
    kv = _kv_content(payload)
    return (_incident_id(kv, payload), kv.get("team", "?"))


def transform_failure(payload: dict) -> tuple:
    kv = _kv_content(payload)
    return (_incident_id(kv, payload), payload.get("content", "no detail"))


def transform_available(payload: dict) -> tuple:
    return (payload.get("content", "unknown_team"),)


def transform_spade_completed(payload: dict) -> tuple:
    kv = _kv_content(payload)
    return (_incident_id(kv, payload), kv.get("team", "?"))


def transform_not_understood(payload: dict) -> tuple:
    """I2: a peer did not understand our message. The incident key comes back in the
    conversation; the reason names the act, so the report says what happened."""
    kv = _kv_content(payload)
    return (_incident_id(kv, payload), "not_understood_by_peer")


def transform_spade_refusal(payload: dict) -> tuple:
    kv = _kv_content(payload)
    return (_incident_id(kv, payload), kv.get("reason", "no reason given"))


def _sanitize(value) -> str:
    """Removes the separators of the k=v;k=v format from values.

    Needed because `location` comes from Gemini as free text and may contain ';' or '=' —
    which would break parsing on the other side (found while designing D1, before it
    happened at run time). The line break came in later, when testing varied inputs: it does
    not break the split on ';', but it splits the log line in two and invalidates the JSON
    the JADE bridge rebuilds on the way back."""
    return (str(value)
            .replace(";", ",")
            .replace("=", "-")
            .replace("\r", " ")
            .replace("\n", " "))


def serialize_incident(msg) -> str:
    """Serializes Goal("handle_incident", (id, urgency, data)) as k=v;k=v.

    The same format SPADE and JADE already use in their replies, instead of the Python dict
    repr the default serializer produced. The domain key goes first. Urgency is not written
    separately: it already comes inside `data`, and repeating it would create two sources
    for the same fact."""
    incident_id, _urgency, data = msg.values
    parts = [f"incident_id={incident_id}"]
    if isinstance(data, dict):
        parts += [f"{k}={_sanitize(v)}" for k, v in data.items()]
    else:
        parts.append(f"description={_sanitize(data)}")
    return ";".join(parts)


def serialize_decision(msg) -> str:
    """Belief("proposal_accepted"/"proposal_declined", (id, team)) as k=v;k=v (D1)."""
    incident_id, team = msg.values[0], msg.values[1]
    return f"incident_id={incident_id};team={_sanitize(team)}"


def incident_correlation(msg) -> str:
    """Domain key to mirror in the envelope's conversation_id (D1)."""
    return msg.values[0]


def serialize_ticket(msg) -> str:
    """Ticket content in the format Jason parses as a belief.

    jacamo-rest asserts the `content` as a term in the agent's belief base, so it needs to
    be a valid Jason predicate — with quotes around the atoms, otherwise text with a space
    or an uppercase letter would become a variable."""
    incident_id, data = msg.values
    type_    = data.get("type", "unknown") if isinstance(data, dict) else data
    location = data.get("location", "not given") if isinstance(data, dict) else "-"
    return (f'new_ticket("{incident_id}",'
            f'"{_jason_term(type_)}","{_jason_term(location)}")')


def _jason_term(value) -> str:
    """Makes the value safe inside a quoted Jason term.

    Quotes and backslashes would break the term. So would a line break: a Jason string
    cannot contain a literal newline, and the same value still becomes JSON on the way back
    through the JADE bridge, whose escaper does not handle newlines. Since the text comes
    free-form from Gemini, this is where it gets cut — found while testing varied inputs,
    before it happened at run time.
    """
    return (str(value)
            .replace('"', "'")
            .replace("\\", "/")
            .replace("\r", " ")
            .replace("\n", " "))


def structural_inconsistencies(data) -> list:
    """INTERNAL inconsistencies of the structure returned by the external source (D13).

    It only looks at the structure, **never at the free text**. That is deliberate: looking
    for words in the description to decide whether the label is right would mean building a
    second classifier inside the agent — worse than the disease, and outside what a BDI
    agent should do. What can be stated without classifying anything is whether the
    structure **contradicts itself**.

    The three rules, and what each one catches:

      1. marked as an incident but without a `type` — the classifier recognized a call and
         could not say what about;
      2. marked as a NON-incident but with `type` filled in — the reverse, and the most
         valuable: it is the shape the false negative documented in
         `docs/evidence/README.md` (the irritated complaint about a burnt-out lamp) would
         have had if the model had recognized the problem and still marked it `false`;
      3. `urgency` missing or outside the declared enum — the enum comes from the very
         schema the adapter sends, the only source of truth about what may come back.

    An empty `location` is **not** on this list, and the omission is the most important
    decision here. It is a real operational problem — without an address the team has
    nowhere to go —, but in two runs what came without a `location` was precisely the
    explicit emergency ("a wire fell on top of the car and there are people trapped inside").
    Downgrading that incident would trade an operational problem for a risk to life. It is
    recorded in the report, without changing the plan.
    """
    if not isinstance(data, dict):
        return []
    found = []
    marked = bool(data.get("is_incident", True))
    type_ = str(data.get("type", "") or "").strip()
    if marked and not type_:
        found.append("marked as an incident but without a type")
    if not marked and type_:
        found.append(f"marked as a non-incident but with type={type_!r}")
    urg = str(data.get("urgency", "") or "").strip()
    if urg not in URGENCIES:
        found.append(f"urgency {urg!r} missing or outside {sorted(URGENCIES)}")
    return found


def incident_literal(data) -> str:
    """Translates the external structure into the literal the plan trigger matches: "yes",
    "no" or "review". The same nature as `transform_work_order_confirmation` — it is
    DECODING, and that is why it lives here and not inside the agent. The agent deliberates
    over the literal, not over the representation the external source chose.

    Missing => treated as an incident. The `/incident` route receives JSON already
    structured by another system, and whoever posts there has already asserted it is an
    incident; requiring the field would break that route's contract, which is the controlled
    mode used by the deterministic batteries. An explicit `is_incident: false` still counts
    on that route too.

    The order matters: **inconsistency takes precedence over the mark**. A structure that
    contradicts itself supports neither "it is an incident" nor "it is not" — it goes to
    review, which is the only outcome that bets on neither reading.
    """
    if not isinstance(data, dict):
        return "yes"
    if structural_inconsistencies(data):
        return "review"
    return "yes" if data.get("is_incident", True) else "no"


def transform_work_order_confirmation(payload: dict) -> tuple:
    """Reduces the status to the closed set WORK_ORDER_STATUSES.

    The coordinator's plans match each status by literal, with no generic trigger; a status
    outside the set would have no plan, and the ticket would vanish silently. That is why it
    becomes "unrecognized", which has its own plan and is treated as a denial -- without an
    explicit authorization there is no handling."""
    # exp2_nativo: the reply is now Jason's native message, sent by .send through
    # jacamo-rest's RestAgArch, and its content is the term ticket_status("INC-0001",
    # authorized) instead of the 'incident_id=..;status=..' text the removed internal action
    # built. Decoding stays here, at the boundary, as before.
    incident_id, status = _ticket_status(payload)
    if status not in WORK_ORDER_STATUSES:
        status = "unrecognized"
    return (incident_id or "?", status)


# ticket_status("<id>", <status atom>) -- the term written by work_order.asl (!confirm)
_TICKET_STATUS = re.compile(r'^\s*ticket_status\(\s*"([^"]*)"\s*,\s*([a-z][A-Za-z0-9_]*)\s*\)\s*$')


def _ticket_status(payload: dict) -> tuple:
    m = _TICKET_STATUS.match(str(payload.get("content", "") or ""))
    return (m.group(1), m.group(2)) if m else (None, "")


def work_order_key(payload: dict):
    """Domain key (D1) of the native JaCaMo reply, which has no conversation field."""
    return _ticket_status(payload)[0]


def configure_channel(port: int = CHANNEL_PORT) -> ExternalChannel:
    """Creates the channel and configures both halves of the boundary (outbound
    destinations and inbound routes). Extracted from main() so that the tests use exactly
    the same configuration as the real scenario — without duplicating the mapping in another
    file, which is precisely where a silent divergence would appear."""
    # exp2_nativo: one channel, three ways in and out (A3). HTTP stays for JaCaMo (its REST
    # inbox) and for the operator; the other two are each platform's OWN transport, declared
    # here and started with the channel. Inbound, the path-less ones pick the route by the
    # match= of each route (A1) -- no rules inside the transports.
    transports = []

    # JADE through ITS OWN inter-platform transport, the FIPA HTTP-MTP (multipart + XML
    # envelope + ACL string), not through JadeBridge. The interaction protocol the messages
    # belong to is configuration.
    transports.append(FipaMtpTransport(
        listen_host="127.0.0.1", listen_port=int(os.environ.get("MASPY_ACC_PORT", "9201")),
        params={"protocol": "fipa-contract-net"},
        tls=JADE_MTP_TLS,   # S3: mutual TLS (None = plain HTTP)
    ))

    # SPADE through ITS OWN messaging (XMPP + spade:x:metadata), not through an HTTP
    # endpoint inside the SPADE application.
    external_xmpp = os.environ.get("XMPP_SERVER", "embedded") == "external"
    transports.append(XmppTransport(
        jid=os.environ.get("MASPY_XMPP_JID", "maspy@localhost"),
        password=local_secret("xmpp_maspy", env="MASPY_XMPP_PASSWORD"),   # S7
        host=os.environ.get("XMPP_HOST", "127.0.0.1"),
        port=int(os.environ.get("XMPP_PORT", "5222")),
        # S4: XMPP_SERVER=external -> an XMPP server with a certificate from the local
        # CA (or XMPP_CA_FILE), VERIFIED here (chain + host name, strict). The default,
        # embedded, is SPADE's embedded pyjabber: its keys ship with the package, so it
        # cannot be verified (see field_team.py for why it is still the default).
        verify_tls=external_xmpp,
        ca_file=(os.environ.get("XMPP_CA_FILE") or os.path.join(ensure_local_ca(), "ca_cert.pem"))
                if external_xmpp else None,
        register=True,
    ))

    channel = ExternalChannel.create(CHANNEL, port=port, transports=transports)

    # S2: the JADE certificate (common name "jade") speaks for provider@jade. With mutual TLS
    # on, crossings from it are transport_authenticated and the /jade/* routes require it.
    if JADE_MTP_SECURE:
        channel.trust_transport_identity("jade", ["provider@jade"])

    # I1: one name per participant, whatever the transport (the names the qualification's
    # boundary logs used). The work order agent reaches the boundary under its bare Jason
    # name; the field team under its XMPP account.
    channel.alias("work_order_agent", "work_order_agent@jacamo")
    channel.alias("team@localhost", "team_alpha@spade")

    # Communication transparency: besides the readable lines on the console, it writes a
    # JSONL with every boundary crossing (who sent what, what went to whom, injection
    # latency, discards and send failures). It is the evidence base of Chapter 5 and what
    # lets one follow the whole run.
    channel.boundary_log.to_file(os.environ.get("BOUNDARY_LOG", "boundary_log.jsonl"))

    # --- Outbound: external destinations addressable by name in the agent's self.send() ---
    # It is here, at the boundary, that "jade_provider" becomes a URL and that a MASPY-native
    # `achieve` becomes the Contract Net `cfp` (D4). The agent knows nothing about it.
    channel.destination(
        JADE_DESTINATION,
        # exp2_nativo: the provider's own ACC instead of the bridge's http://localhost:7000/cfp
        JADE_MTP_URL,
        performatives={"achieve": "cfp"},          # negotiation (Plan B) — D4
        receiver="provider@jade", ontology="power_grid", priority=0,
        serialize=serialize_incident,
        language=LANGUAGE_KV, correlation=incident_correlation,
        deadline_s=JADE_DEADLINE_S,
    )
    # Work order system (JaCaMo). jacamo-rest only understands `tell` in the agent's inbox;
    # the jacamo-rest profile does inform -> tell. The MASPY agent does not know that: it
    # addresses "work_order_system" by name, as it does with JADE and SPADE.
    channel.destination(
        WORK_ORDER_DESTINATION,
        f"http://{_detect_local_ip()}:8080/agents/{WORK_ORDER_JASON_AGENT}/inbox",
        performatives={"achieve": "inform"},
        profile="jacamo-rest",
        receiver=f"{WORK_ORDER_JASON_AGENT}@jacamo",
        serialize=serialize_ticket,
        # What leaves from here is a Jason term (`new_ticket("INC-0001","type","location")`),
        # not a key=value pair as with the other destinations. Declaring that in the
        # envelope is what lets the receiver know how to parse — and what stops the boundary
        # from claiming a format it does not produce.
        language=LANGUAGE_JASON, correlation=incident_correlation,
        deadline_s=WORK_ORDER_DEADLINE_S,
    )
    # exp2_nativo: the coordinator's answer to a proposal. Same provider, same ACC; the MASPY
    # `tell` becomes accept-proposal or reject-proposal, and the HTTP-MTP transport makes it
    # a reply (in-reply-to) to the proposal of the same conversation (the incident key).
    for name, act in ((JADE_AWARD_DESTINATION, "accept-proposal"),
                      (JADE_DECLINE_DESTINATION, "reject-proposal")):
        channel.destination(
            name, JADE_MTP_URL,
            performatives={"tell": act},
            receiver="provider@jade", ontology="power_grid", priority=0,
            serialize=serialize_decision,
            language=LANGUAGE_KV, correlation=incident_correlation,
            # the completion (inform) is the reply an acceptance waits for
            deadline_s=JADE_DEADLINE_S if act == "accept-proposal" else None,
        )
    channel.destination(
        FIELD_TEAM_DESTINATION,
        # exp2_nativo: the team's XMPP identity instead of http://localhost:6000/delegation
        "xmpp://team@localhost",
        performatives={"achieve": "request"},      # direct delegation (Plan A)
        receiver="team@spade", ontology="power_grid", priority=0,
        serialize=serialize_incident,
        language=LANGUAGE_KV, correlation=incident_correlation,
        deadline_s=FIELD_TEAM_DEADLINE_S,
    )

    # --- Inbound: HTTP routes -> Belief ---
    # source= on the routes without a FIPA envelope: whoever posts plain JSON declares no
    # `sender`, and without it the belief would arrive as source="self" (D8). The /jade/* and
    # /spade/* routes do not need to declare it: the envelope carries the real sender.
    channel.route("/call", belief="call_text", target="coordinator",
                  transform=lambda p: (p.get("text", ""),), source="operator")
    # belief="incident_received" (not "incident"): whoever posts structured JSON delivers an
    # incident still WITHOUT identity — registration, and therefore the key, belongs to the
    # coordinator (D1). Both inbound paths converge in register_incident.
    channel.route("/incident", belief="incident_received", target="coordinator",
                  transform=lambda p: (p, incident_literal(p)), source="external")
    # A single route for both answers of the work order system: what discriminates
    # authorization from denial is PLAN SELECTION in the agent (literal in the trigger), not
    # the HTTP path — so a new status does not require a new route.
    channel.route("/jacamo/ticket", belief="ticket_confirmed", target="coordinator",
                  transform=transform_work_order_confirmation,
                  key=work_order_key)  # exp2_nativo: native reply has no conversation_id
    # match= (A1): how path-less transports (HTTP-MTP here) reach the same routes.
    channel.route("/jade/proposal", belief="jade_proposal", target="coordinator",
                  transform=transform_proposal,
                  match={"sender": "provider@jade", "performative": "propose"},
                  verified_only=JADE_MTP_SECURE)   # S2
    channel.route("/jade/completed", belief="service_completed_jade", target="coordinator",
                  transform=transform_completed,
                  match={"sender": "provider@jade", "performative": "inform"},
                  verified_only=JADE_MTP_SECURE)   # S2
    channel.route("/jade/failure", belief="service_failed_jade", target="coordinator",
                  transform=transform_failure,
                  match={"sender": "provider@jade", "performative": "failure"},
                  verified_only=JADE_MTP_SECURE)   # S2
    channel.route("/spade/available", belief="provider_available", target="coordinator",
                  transform=transform_available,
                  match={"sender": "team@localhost", "performative": "inform",
                         "ontology": "availability"})
    # A separate route for the refusal (and not a field inspected inside the agent): it is
    # the ROUTE that interprets "refused", the same way as "available" and "completed" —
    # the same criterion already applied to the JADE bridge (D5/D7).
    channel.route("/spade/refusal", belief="service_refused_spade", target="coordinator",
                  transform=transform_spade_refusal,
                  match={"sender": "team@localhost", "performative": "refuse"})
    # I2: a not-understood answer reaches the plans that already exist -- from the market it
    # is a failure, from the standby team it is a refusal -- instead of being discarded.
    channel.route("/jade/not_understood", belief="service_failed_jade", target="coordinator",
                  transform=transform_not_understood,
                  verified_only=JADE_MTP_SECURE,   # S2
                  match={"sender": "provider@jade", "performative": "not-understood"})
    channel.route("/spade/not_understood", belief="service_refused_spade", target="coordinator",
                  transform=transform_not_understood,
                  match={"sender": "team@localhost", "performative": "not-understood"})
    channel.route("/spade/completed", belief="service_completed_spade", target="coordinator",
                  transform=transform_spade_completed,
                  match={"sender": "team@localhost", "performative": "inform",
                         "ontology": "power_grid"})

    return channel


def main():
    # Plan trace for the series of ten runs (docs/series-protocol.md, 7.1): off unless
    # PLAN_TRACE names the file. It wraps plan execution from outside the class.
    if os.environ.get("PLAN_TRACE"):
        import plan_trace
        plan_trace.install(IncidentCoordinator, globals(), os.environ["PLAN_TRACE"])

    channel = configure_channel()

    agent = IncidentCoordinator("coordinator")
    Admin().connect_to([agent], [channel])

    # NO poller. The JacamoRestPoller (Phase 4.2, D7/D8) polled the organization's state
    # every 5 s to inject `action_enabled`. It was the approximation available while JaCaMo
    # was a passive observatory. With D6 it became the work order system: MASPY ASKS, per
    # incident, and the organization ANSWERS — the right information arrives at the right
    # time, with the incident key attached, instead of a global aggregate sampled by a clock.
    # The poller (jacamo_rest_client.py, with its manual test try_poller.py) was removed on
    # 2026-09-30, since nothing used it any more; it is under the pre-traducao tag
    # (Maspy/jacamo_rest_client.py, Maspy/testar_poller.py).

    print("=" * 55)
    print("  Incident Coordinator - Urban Power Grid")
    print(f"  Call endpoint       : POST http://localhost:{CHANNEL_PORT}/call  (free text)")
    print(f"  Incident endpoint   : POST http://localhost:{CHANNEL_PORT}/incident  (structured JSON)")
    print(f"  JADE callbacks      : POST http://localhost:{CHANNEL_PORT}/jade/*")
    print(f"  SPADE callbacks     : POST http://localhost:{CHANNEL_PORT}/spade/*")
    print("=" * 55)

    try:
        Admin().start_system()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
