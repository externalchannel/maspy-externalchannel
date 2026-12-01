// Orchestrator — Phase 2 (Moise organization), support for the curl validation (task 2.5)
//
// Creates the power_grid.xml organization, the incident_group group and the
// incident_response_sch scheme; adopts the eight roles (leaving qualified_electrician for
// last) and satisfies the goals in the order of Section 5.3 of the plan, with .wait() between
// steps, so that GET /organisations/power_grid can be queried through curl between them and
// show:
//   - isWellFormed: false -> true, exactly when qualified_electrician is adopted;
//   - goals[].enabled following the declared sequence (the parallel block only enables after
//     grid_deenergized; grid_reenergized only enables after the three in the parallel block).
//
// It does not coordinate SPADE/JADE/MASPY — that is the scope of Phase 4 onwards. This single
// agent is a test orchestrator for the organization, in the same spirit as the "one" agent
// in src/agt/one.asl (validated in the survey of Section 3.1 of the plan).

!start.

+!start <-
    .print("=== Phase 2 — orchestrator of the power_grid organization ===");
    // jacamo-rest exposes GET /organisations/{X} by the NAME OF THE WORKSPACE containing the
    // OrgBoard artifact, not by the artifact's own name (confirmed while running:
    // GET /organisations returned ["orgWks"], not ["power_grid"], when the workspace was
    // called "orgWks" — see docs/phase2-moise-organization.md). That is why the workspace is
    // created with this name, not a generic one such as "orgWks".
    createWorkspace(power_grid);
    joinWorkspace(power_grid,Ofa);
    !create_organization(Ofa);
    !create_group;
    !adopt_non_critical_roles;
    .wait(3000);
    .print(">>> curl now: isWellFormed must be false (qualified_electrician vacant) <<<");
    .wait(5000);
    !adopt_electrician;
    .wait(1000);
    .print(">>> curl now: isWellFormed must be true (eight 1..1 roles filled) <<<");
    .wait(5000);
    !create_scheme;
    !run_response;
    .

+!create_organization(Ofa) <-
    // Artifact name = name exposed by jacamo-rest in GET /organisations/{name} — hence
    // "power_grid" here, not "org" (a mistake in the initial draft: one.asl uses the artifact
    // "org" literally, which would have exposed /organisations/org instead of the endpoint
    // documented in docs/phase2-moise-organization.md).
    organisation::makeArtifact(power_grid,"ora4mas.nopl.OrgBoard",["src/org/power_grid.xml"],OIa)[wid(Ofa)];
    organisation::focus(OIa);
    .

+!create_group <-
    organisation::createGroup(group1,incident_group,Gid);
    organisation::focus(Gid);
    .

+!adopt_non_critical_roles <-
    organisation::adoptRole(incident_coordinator);
    organisation::adoptRole(isolation_team);
    organisation::adoptRole(assessment_team);
    organisation::adoptRole(pruning_team);
    organisation::adoptRole(maintenance_team);
    organisation::adoptRole(signalling_team);
    organisation::adoptRole(inspection_team);
    .

+!adopt_electrician <-
    organisation::adoptRole(qualified_electrician);
    .

+!create_scheme <-
    // Scheme artifact name as a STRING ("scheme1"), not an atom — the same convention as
    // bob.asl/one.asl (createScheme/addScheme use a string; only createGroup uses an atom).
    // Found while debugging "Artifact not found" in commitGoal.
    organisation::createScheme("scheme1",incident_response_sch,Sid);
    organisation::focus(Sid);
    organisation::addScheme("scheme1");
    organisation::commitMission(management_response)[artifact_id(Sid)];
    organisation::commitMission(isolate_area)[artifact_id(Sid)];
    organisation::commitMission(assess_technically)[artifact_id(Sid)];
    organisation::commitMission(deenergize_grid)[artifact_id(Sid)];
    organisation::commitMission(prune)[artifact_id(Sid)];
    organisation::commitMission(replace_component)[artifact_id(Sid)];
    organisation::commitMission(signal_road)[artifact_id(Sid)];
    organisation::commitMission(reenergize_grid)[artifact_id(Sid)];
    organisation::commitMission(final_inspection)[artifact_id(Sid)];
    .print(">>> curl now: goals[].enabled — only 'area_isolated' must be true <<<");
    .wait(5000);
    .

+!run_response <-
    !fulfil(area_isolated);
    !fulfil(assessment_done);
    !fulfil(grid_deenergized);
    .print(">>> curl now: the three goals of the parallel block must be enabled=true <<<");
    .wait(5000);
    !fulfil(pruning_done);
    !fulfil(component_replaced);
    !fulfil(signalling_installed);
    .print(">>> curl now: grid_reenergized must be enabled=true <<<");
    .wait(5000);
    !fulfil(grid_reenergized);
    !fulfil(inspection_done);
    // Found while running: isSatisfied of the root goal (incident_handled) is NOT derived
    // automatically from the satisfaction of its children in this Moise version — it stayed
    // "false" even with the 9 leaf goals "true". It needs the same explicit goalAchieved.
    !fulfil(incident_handled);
    .print("=== Response completed — incident_handled must be isSatisfied=true ===");
    .

+!fulfil(Goal) <-
    // Explicit artifact_id, like the proven acceptScheme pattern in bob.asl/alice.asl
    // (lookupArtifact + [artifact_id(...)]) — without it, with the orchestrator focused on
    // three organization artifacts at the same time (org board, group and scheme), implicit
    // artifact resolution failed with "Artifact not found" (found while running, see
    // docs/phase2-moise-organization.md).
    //
    // NO commitGoal: I decompiled ora4mas.nopl.SchemeBoard (moise-0.13.jar, downloaded by
    // this project's Gradle) and that class has no "commitGoal" method at all — only
    // commitMission(String) and goalAchieved(String). bob.asl/alice.asl (the reference) call
    // commitGoal before goalAchieved, but that method does not exist in this Moise version
    // (0.13); "Unknown operation commitGoal" confirmed while running.
    organisation::lookupArtifact("scheme1", Sid);
    organisation::goalAchieved(Goal)[artifact_id(Sid)];
    .print("Goal satisfied: ", Goal);
    .wait(2000);
    .

{ include("$jacamoJar/templates/common-cartago.asl") }
{ include("$jacamoJar/templates/common-moise.asl") }
