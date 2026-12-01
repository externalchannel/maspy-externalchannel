// Work order system — D6
//
// JaCaMo here is the work order system consumed by MASPY: it does not schedule nor choose
// who handles the incident. It answers a single question, which none of the other
// platforms can answer — *may* the work start? — and the answer comes from the Moise
// organizational model, not from an `if` in the agent:
//
//   well-formed group  <=> the eight 1..1 roles are filled, including
//                          qualified_electrician, whose absence is a safety impediment
//                          (comment in power_grid.xml)
//
// Each authorized ticket instantiates its OWN scheme (one work order per incident).
//
// Both outcomes shown in a single run: the electrician role is adopted last, after the
// electrician arrives — the same device already used in Phase 2's orchestrator.asl to
// show isWellFormed turning false->true. A ticket arriving before that is DENIED; after,
// AUTHORIZED.
//
// Note what this file does NOT contain: no URL. The agent only speaks the domain (D7).
//
// exp2_nativo (10/11/2026): the work_order.confirm internal action was REMOVED. The reply
// to MASPY goes through Jason's own .send, carried by jacamo-rest's RestAgArch (inherited
// by WebAgArch), which POSTs to the receiver when it is an http URL. The URL is not in
// this file: it is the belief maspy_ticket_route/1, declared in incident.jcm. `tell` is
// Jason's native performative, not a protocol choice of this agent.

+!confirm(Id, Status) : maspy_ticket_route(Url)
   <- .send(Url, tell, ticket_status(Id, Status)).

/* ------------------------------------------------------------------ */
/* Configuration                                                       */
/* ------------------------------------------------------------------ */

// The qualified electrician does NOT arrive by clock. The 1st run showed why: the 20 s
// window counted from the agent's start, but the script only launches MASPY 20 s after the
// PORT is up — the electrician arrived before the 1st ticket and both were authorized. Now
// their arrival is an event (belief electrician_available), sent by the test script between
// one ticket and the next, which makes the demonstration deterministic instead of
// timing-dependent.

/* ------------------------------------------------------------------ */
/* Organization start-up (same sequence proven in Phase 2)             */
/* ------------------------------------------------------------------ */

!start.

+!start <-
    .print("Starting the work order system...");
    // jacamo-rest exposes GET /organisations/{X} by the WORKSPACE NAME, not the artifact's
    // (Phase 2 finding, see docs/phase2-moise-organization.md).
    createWorkspace(power_grid);
    joinWorkspace(power_grid, Ofa);
    organisation::makeArtifact(power_grid, "ora4mas.nopl.OrgBoard",
                               ["src/org/power_grid.xml"], OIa)[wid(Ofa)];
    organisation::focus(OIa);
    organisation::createGroup(group1, incident_group, Gid);
    organisation::focus(Gid);
    !adopt_non_critical_roles;
    .print("Roles adopted, EXCEPT qualified_electrician.");
    !diagnose("without electrician");
    .print(">>> No qualified electrician - tickets will be DENIED <<<");
    .print("=== Work order system ready - waiting for tickets from MASPY ===").

// Diagnosis: the decision to authorize depends on the GroupBoard's observable property.
// If its name or value is not the expected one, EVERY ticket would be denied silently and
// it would look like a logic error. Printing what the agent actually observes turns that
// failure mode into an explicit signal, already on the first run.
// It tests BOTH forms because the 1st run showed both lists empty, even with seven roles
// adopted without error: the GroupBoard's observable properties do not reach the default
// namespace. The likely cause is the `organisation::` prefix used in the focus -- in Jason
// that is a NAMESPACE, so the beliefs become organisation::formationStatus(...). Phase 2
// never read an observable property (it only called operations), which is why this had
// never shown up.
+!diagnose(Moment) <-
    .findall(S, formationStatus(S), L1);
    .findall(S, organisation::formationStatus(S), L2);
    .print("[diag: ", Moment, "] formationStatus without namespace = ", L1,
           " | with namespace = ", L2);
    .findall(R, play(_, R, _), L3);
    .findall(R, organisation::play(_, R, _), L4);
    .print("[diag: ", Moment, "] roles without namespace = ", L3,
           " | with namespace = ", L4).

+!adopt_non_critical_roles <-
    organisation::adoptRole(incident_coordinator);
    organisation::adoptRole(isolation_team);
    organisation::adoptRole(assessment_team);
    organisation::adoptRole(pruning_team);
    organisation::adoptRole(maintenance_team);
    organisation::adoptRole(signalling_team);
    organisation::adoptRole(inspection_team).

// The qualified electrician's arrival on shift. It is a domain fact (staff roster),
// reported from outside — not a decision of the MASPY coordinator, which does not roster
// teams. In the experiment, the test script reports it.
+electrician_available[source(Sender)] <-
    .print("Qualified electrician arrived (reported by ", Sender, ") - adopting the role");
    organisation::adoptRole(qualified_electrician);
    .wait(1000);
    !diagnose("with electrician");
    .print(">>> Well-formed group - tickets can be AUTHORIZED <<<");
    !reassess_pending.

// The ORGANIZATION takes the initiative. Up to here, almost every interaction started from
// the coordinator; this is the case where the other end seeks out MASPY on its own, to say
// that a ticket denied before is now authorized. On the MASPY side there is nothing new:
// the same ticket_confirmed(Id,"authorized") arrives and the plan that already exists fires.
+!reassess_pending :
    organisation::formationStatus(ok) <-
    .findall(pending(Id, Type, Location), ticket_pending(Id, Type, Location), List);
    .length(List, Count);
    .print("Reassessing ", Count, " pending ticket(s)");
    !release_pending(List).

// Without a well-formed group there is nothing to reassess: pending tickets stay pending.
+!reassess_pending <-
    .print("Group is still not well formed - pending tickets remain on hold").

+!release_pending([]).

+!release_pending([pending(Id, Type, Location)|Rest]) <-
    -ticket_pending(Id, Type, Location);
    .print("Pending ticket ", Id, " (", Type, " at ", Location, ") - NOW AUTHORIZED");
    !open_work_order(Id);
    !release_pending(Rest).

/* ------------------------------------------------------------------ */
/* Handling the tickets opened by MASPY                                */
/* ------------------------------------------------------------------ */

// Discrimination is by CONTEXT, not by `if`: what decides which plan applies is the
// organization's state — formationStatus is an observable property of the GroupBoard,
// which the agent started observing with focus(Gid).
//
// The `organisation::` namespace was CONFIRMED in the 2026-09-05 run: the GroupBoard's
// observable properties only exist there (without the namespace the result was always
// empty). That is why a single authorization plan remains.
+new_ticket(Id, Type, Location)[source(Sender)] : organisation::formationStatus(ok) <-
    .print("Ticket ", Id, " from ", Sender, ": ", Type, " at ", Location, " - AUTHORIZED");
    !open_work_order(Id).

// Denying is NOT discarding. A branch touching the wiring does not stop existing because
// nobody came on shift: the ticket stays PENDING here, which is where it belongs. This
// agent is a work order system, and keeping a ticket queue is its identity in the domain
// -- the MASPY coordinator must not become a depot for work the organization has not yet
// authorized.
//
// The pending state belongs to THIS AGENT, not to the organizational model: Moise
// describes roles, groups and schemes, not ticket queues. The distinction is worth
// recording so as not to attribute to Moise more than it does.
+new_ticket(Id, Type, Location)[source(Sender)] <-
    .print("Ticket ", Id, " DENIED - group is not well formed ",
           "(qualified electrician missing; intervening without one is a safety impediment)");
    +ticket_pending(Id, Type, Location);
    .print("Ticket ", Id, " held as PENDING - it will be reassessed when the group ",
           "becomes well formed");
    !confirm(Id, denied_no_qualified_electrician).

// One work order per incident: each ticket instantiates its own scheme.
+!open_work_order(Id) <-
    .concat("sch_", Id, Scheme);
    // Scheme name as a STRING (not an atom) — convention confirmed in Phase 2 while
    // debugging "Artifact not found".
    organisation::createScheme(Scheme, incident_response_sch, Sid);
    // NO focus(Sid): observing the scheme dumped ~1300 lines of
    // "EXCEPTION - processing new obs prop goalState(...)" in the previous run, one per goal
    // and per transition. Nothing here reads an observable property of the scheme — the
    // decision comes from the GroupBoard —, and createScheme/addScheme/commitMission work
    // with an explicit artifact_id. If the goals' `enabled` ever needs to be read, the focus
    // comes back together with the handling of those properties.
    organisation::addScheme(Scheme);
    !commit_missions(Sid);
    .print("Work order ", Scheme, " opened for ticket ", Id);
    !confirm(Id, authorized).

+!commit_missions(Sid) <-
    organisation::commitMission(management_response)[artifact_id(Sid)];
    organisation::commitMission(isolate_area)[artifact_id(Sid)];
    organisation::commitMission(assess_technically)[artifact_id(Sid)];
    organisation::commitMission(deenergize_grid)[artifact_id(Sid)];
    organisation::commitMission(prune)[artifact_id(Sid)];
    organisation::commitMission(replace_component)[artifact_id(Sid)];
    organisation::commitMission(signal_road)[artifact_id(Sid)];
    organisation::commitMission(reenergize_grid)[artifact_id(Sid)];
    organisation::commitMission(final_inspection)[artifact_id(Sid)].

// Safety net: if opening fails for any reason, MASPY needs to know — without this the
// incident would wait until the deadline expired (D3), with no cause in the log.
-!open_work_order(Id) <-
    .print("FAILED to open the work order for ticket ", Id);
    !confirm(Id, failed_to_open_work_order).

{ include("$jacamoJar/templates/common-cartago.asl") }
{ include("$jacamoJar/templates/common-moise.asl") }
