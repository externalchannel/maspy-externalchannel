package spade;

import jason.asSemantics.*;
import jason.asSyntax.*;
import java.net.URI;
import java.net.http.*;
import java.net.http.HttpRequest.BodyPublishers;

public class send_msg extends DefaultInternalAction {

    @Override
    public Object execute(TransitionSystem ts, Unifier un, Term[] args) throws Exception {

        String performative = ((StringTerm) args[0]).getString();
        String json;

        // A CFP sends ZIP + State as separate fields (Option A)
        // Other performatives (accept_proposal, inform) keep the content field
        if (args.length == 3) {
            String zip   = ((StringTerm) args[1]).getString();
            String state = ((StringTerm) args[2]).getString();
            json = "{"
                + "\"performative\": \"" + performative + "\","
                + "\"zip\": \""          + zip          + "\","
                + "\"state\": \""        + state        + "\""
                + "}";
        } else {
            String content = ((StringTerm) args[1]).getString();
            json = "{"
                + "\"performative\": \"" + performative + "\","
                + "\"content\": \""      + content      + "\""
                + "}";
        }

        HttpClient client = HttpClient.newHttpClient();
        HttpRequest request = HttpRequest.newBuilder()
            .uri(URI.create("http://localhost:5000/inbox_spade"))
            .header("Content-Type", "application/json")
            .POST(BodyPublishers.ofString(json))
            .build();

        // sendAsync — does not block the agent's BDI cycle
        client.sendAsync(request, HttpResponse.BodyHandlers.ofString());

        return true;
    }
}
