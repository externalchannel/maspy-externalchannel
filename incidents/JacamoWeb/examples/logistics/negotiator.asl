// negotiator.asl — v3.0 (Phase 3: JaCaMo boundary fixed — no wrapping envelope)
//
// Up to v2.0, proposals and notifications arrived wrapped in a generic predicate with the
// performative as its first argument, compared as a string literal in the plan body, and
// provenance was lost in the manual unwrapping (+proposal(...) without [source(...)]) — a
// leak measured and documented in docs/phase1-baseline.md (4 occurrences, see the history
// in examples/logistica/ under the wesaac-2026-poc tag of the experimento/ repository).
//
// From v3.0 on, the unwrapping no longer exists in this file: what decides the effect of the
// performative (propose/inform => belief) is the SPADE side of the boundary
// (Spade/carriers_spade.py, method send_to_jacamo), symmetric to what the ExternalChannel
// does on the MASPY side (docs/phase3-jacamo-boundary.md explains the decision and why it
// does not live on the JaCaMo/jacamo-rest side, which is third-party core, out of scope).
// This agent only sees the domain predicates, already carrying the provenance jacamo-rest
// assigns natively from the POST's "sender" field.

/* When the lookup agent reports the state, the auction starts */
+delivery_state(Zip, State)
  <- .print("Negotiator received ZIP ", Zip, " for state ", State);
     .abolish(proposal_received(_,_,_));
     .abolish(winner(_,_,_));
     +current_delivery(Zip, State);
     .print("=> Sending a Call for Proposal (CFP) to the SPADE network...");
     spade.send_msg("cfp", Zip, State).

/* Receives the carriers' proposals through SPADE — it arrives directly as proposal/3,
   with no envelope, with the provenance (original carrier) already attached by jacamo-rest */
+proposal(Name, Cost, Eta)[source(Sender)]
  <- .print("Got a proposal from ", Sender, ": Carrier ", Name, " | R$ ", Cost, " | ETA: ", Eta);
     !check_winner.

/* Decision logic — elects the lowest-cost carrier */
+!check_winner
  : not winner(_,_,_) &
    proposal("A", CA, PA) &
    proposal("B", CB, PB) &
    proposal("C", CC, PC) &
    CA <= CB & CA <= CC
  <- +winner("A", CA, PA);
     .print("Winner chosen: A (Cost ", CA, ")");
     spade.send_msg("accept_proposal", "A").

+!check_winner
  : not winner(_,_,_) &
    proposal("A", CA, PA) &
    proposal("B", CB, PB) &
    proposal("C", CC, PC) &
    CB <= CA & CB <= CC
  <- +winner("B", CB, PB);
     .print("Winner chosen: B (Cost ", CB, ")");
     spade.send_msg("accept_proposal", "B").

+!check_winner
  : not winner(_,_,_) &
    proposal("A", CA, PA) &
    proposal("B", CB, PB) &
    proposal("C", CC, PC) &
    CC <= CA & CC <= CB
  <- +winner("C", CC, PC);
     .print("Winner chosen: C (Cost ", CC, ")");
     spade.send_msg("accept_proposal", "C").

+!check_winner <- true.

/* Receives the full election report of the MASPY fleet — no envelope
   Format: delivery_completed(Vehicle, Distance, Time)
   Example: delivery_completed("vehicle_a_1", 0.28, 0.6)          */
+delivery_completed(Vehicle, Distance, Time)[source(Sender)]
  <- .print("==================================================");
     .print(" SUCCESS! SPADE confirmed the delivery!");
     .print("   Winning vehicle : ", Vehicle);
     .print("   Distance        : ", Distance, " km");
     .print("   Delivery time   : ", Time, " s");
     .print("   Source          : ", Sender);
     .print("==================================================").

/* Fallback — old confirmation format (compatibility), no envelope */
+delivery_completed(Name)[source(Sender)]
  <- .print("==================================================");
     .print(" SUCCESS! SPADE confirmed the delivery by Carrier ", Name);
     .print("==================================================").

/* Real-time tracking — comes DIRECTLY from the MASPY vehicle (Option D)
   It does not go through SPADE. The vehicle sends status events via jacamo-rest.
   Format: vehicle_status(Vehicle, Status, Zip, Distance)
   Possible statuses: "out_for_delivery", "en_route", "delivered"   */
+vehicle_status(Vehicle, Status, Zip, Distance)[source(Sender)]
  <- .print("[Tracking] ", Vehicle, " -> ", Status,
            " | ZIP ", Zip, " | ", Distance, " km", " | source: ", Sender).
