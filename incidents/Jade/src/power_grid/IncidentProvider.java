package power_grid;

import jade.core.Agent;
import jade.domain.FIPAAgentManagement.FailureException;
import jade.domain.FIPAAgentManagement.NotUnderstoodException;
import jade.domain.FIPAAgentManagement.RefuseException;
import jade.domain.FIPANames;
import jade.lang.acl.ACLMessage;
import jade.lang.acl.MessageTemplate;
import jade.proto.ContractNetResponder;

/**
 * JADE provider — Phase 5 (D5) of the experiment plan.
 *
 * Deliberate use of jade.proto.ContractNetResponder WITH NO ADAPTATION AT ALL: it is JADE's
 * own reference class, with the Contract Net protocol's standard message template
 * (FIPA_CONTRACT_NET). That is what makes FIPA conformance VERIFIED and not merely declared
 * (Section 6 of the plan, Phase 5) — if this agent needed any adjustment to talk to the MASPY
 * coordinator, the conformance would have been built for the test.
 *
 * Simplified scope of this round (author's decision, 2026-08-27): Contract Net without a
 * counter-proposal — cfp -> propose -> accept-proposal -> inform. The counter-proposal (D3) is
 * left for a future iteration; the standard class already supports it without changes when
 * the time comes (the hook is the same, handleCfp/handleAcceptProposal).
 */
public class IncidentProvider extends Agent {

    private static final double BASE_COST = 200.0;
    private static final int BASE_ETA_MIN = 30;

    @Override
    protected void setup() {
        // See JadeBridge.setup() — explicit UTF-8 console, same finding (accents became "?").
        System.setOut(new java.io.PrintStream(System.out, true, java.nio.charset.StandardCharsets.UTF_8));
        System.setErr(new java.io.PrintStream(System.err, true, java.nio.charset.StandardCharsets.UTF_8));

        String teamName = "single_team";
        Object[] args = getArguments();
        if (args != null && args.length > 0) {
            teamName = String.valueOf(args[0]);
        }
        final String team = teamName;

        System.out.println("[" + getLocalName() + "] Provider ready (" + team + "), waiting for a CFP...");

        MessageTemplate template = MessageTemplate.and(
                MessageTemplate.MatchProtocol(FIPANames.InteractionProtocol.FIPA_CONTRACT_NET),
                MessageTemplate.MatchPerformative(ACLMessage.CFP));

        addBehaviour(new ContractNetResponder(this, template) {

            @Override
            protected ACLMessage handleCfp(ACLMessage cfp)
                    throws RefuseException, FailureException, NotUnderstoodException {
                System.out.println("[" + getLocalName() + "] CFP received from " + cfp.getSender().getLocalName()
                        + ": " + cfp.getContent());

                double cost = BASE_COST + (Math.random() * 50 - 25);
                int eta = BASE_ETA_MIN + (int) (Math.random() * 20);

                // Domain key echoed from the cfp (D1): it is what lets the coordinator know
                // WHICH incident this proposal refers to when there are simultaneous calls.
                // Note that this is application content, inside handleCfp — the standard
                // ContractNetResponder still has no adaptation at all, and FIPA conformance
                // remains verified, not declared.
                String incidentId = extractField(cfp.getContent(), "incident_id");

                ACLMessage propose = cfp.createReply();
                propose.setPerformative(ACLMessage.PROPOSE);
                // Explicit Locale.US — the JVM's default locale (pt-BR on the development
                // machine) uses a comma as the decimal separator in %f, which would break
                // parsing on the Python side (found while running: "cost=203,46" instead of
                // "cost=203.46").
                propose.setContent(String.format(java.util.Locale.US,
                        "incident_id=%s;team=%s;cost=%.2f;eta_min=%d",
                        incidentId, team, cost, eta));

                System.out.println("[" + getLocalName() + "] -> propose: " + propose.getContent());
                return propose;
            }

            @Override
            protected ACLMessage handleAcceptProposal(ACLMessage cfp, ACLMessage propose, ACLMessage accept)
                    throws FailureException {
                System.out.println("[" + getLocalName() + "] Proposal accepted! Executing (simulated)...");
                try {
                    Thread.sleep(1500);
                } catch (InterruptedException ignored) {
                    Thread.currentThread().interrupt();
                }

                // The original cfp arrives as a parameter of this hook, so the key comes from
                // the message that opened the negotiation — not from state kept in the agent.
                String incidentId = extractField(cfp.getContent(), "incident_id");

                ACLMessage inform = accept.createReply();
                inform.setPerformative(ACLMessage.INFORM);
                inform.setContent(String.format(
                        "incident_id=%s;team=%s;status=completed", incidentId, team));
                System.out.println("[" + getLocalName() + "] -> inform: " + inform.getContent());
                return inform;
            }
        });
    }

    /**
     * Reads a field from content in the k=v;k=v format used at the boundary — the same format
     * the MASPY coordinator produces (serialize_incident) and the bridge passes on untouched.
     * See D1 in docs/authorized-flow-decisions.md.
     */
    private static String extractField(String content, String field) {
        if (content == null) {
            return "?";
        }
        for (String pair : content.split(";")) {
            int eq = pair.indexOf('=');
            if (eq > 0 && pair.substring(0, eq).trim().equals(field)) {
                return pair.substring(eq + 1).trim();
            }
        }
        return "?";
    }
}
