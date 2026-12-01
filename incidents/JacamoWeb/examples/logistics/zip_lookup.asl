// zip_lookup.asl
!start.

+!start
  <- .print("Lookup agent started.");
     // Test ZIP code (Brazilian CEP) to trigger the flow
     !lookup_zip("01001000").

+!lookup_zip(Zip)
  <- .print("Querying the API for ZIP code: ", Zip);
     lookupArtifact("zipApi", A);
     focus(A);
     lookupZip(Zip).

+zip_result(Zip, State)
  <- .print("Success! State: ", State);
     // Sends it to the negotiator (which will now trigger the external auction)
     .send(negotiator, tell, delivery_state(Zip, State)).

+zip_error(Reason)
  <- .print("API error: ", Reason).
