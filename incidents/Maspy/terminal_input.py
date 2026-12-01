"""Call input window of the demonstration (window 4).

The operator types a call as free text, and this script sends it over HTTP to the coordinator's
ExternalChannel. The command 'pair' sends the two calls of steps 3 and 4 in sequence.

Prerequisite: incident_coordinator.py running (port 9200) with GEMINI_API_KEY set.
Usage: python terminal_input.py
"""

import time

import requests

CALL_URL = "http://localhost:9200/call"


CALL_STEP_3 = "there is a fallen pole blocking the main street"
CALL_STEP_4 = "the wiring near the school is throwing sparks"
PAIR_INTERVAL_S = 2


def send_call(text: str) -> bool:
    try:
        resp = requests.post(CALL_URL, json={"text": text}, timeout=5)
        print(f"Sent to the coordinator | status {resp.status_code}")
        return True
    except requests.RequestException as e:
        print(f"ERROR sending to the coordinator: {e}")
        return False


def send_pair():
    """Steps 3 and 4 in sequence, without depending on typing.

    Step 4 only exercises the refusal if the 2nd call arrives WHILE the team is handling the
    1st.

    It does NOT guarantee WHICH of the two goes to the team: the coordinator's two plans run
    concurrently, the two calls to Gemini overlap, and whichever answers first gets the team.

    That does not weaken the demonstration — what it needs to prove is that ONE ties up the
    team and the OTHER is refused and re-deliberated, and that happens either way. It just
    cannot be announced in advance which will be which.
    """
    print("  Step 3 and step 4, in sequence:")
    print(f"    1) {CALL_STEP_3}")
    if not send_call(CALL_STEP_3):
        return
    time.sleep(PAIR_INTERVAL_S)
    print(f"    2) {CALL_STEP_4}")
    send_call(CALL_STEP_4)
    print("  Watch the coordinator window: one of the two ties up the in-house team")
    print("  (Plan A, SPADE) and the other is refused because the team is busy and goes")
    print("  to auction in JADE. Which will be which depends on which Gemini call answers")
    print("  first.")


def main():
    print("=" * 62)
    print("  Call input - Urban Power Grid")
    print()
    print("  Type the call as free text.")
    print("  Commands: 'pair' - sends two calls in sequence")
    print("            'quit' - exits")
    print("=" * 62)
    while True:
        try:
            text = input("\nCall: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if text.lower() in ("quit", "exit"):
            break
        if not text:
            continue
        if text.lower() in ("electrician", "qualified electrician"):
            # Without this guard the command would become CALL TEXT: it would go to Gemini,
            # which would invent an incident from the word, and the demonstration would get
            # a phantom INC-xxxx. Whoever types it out of habit needs to be warned, not
            # silently obeyed.
            print("  The staff roster moved out of here: use window 6 (Staff roster).")
            print("  This terminal takes calls; rostering a team is a fact of the")
            print("  utility, not a decision of the coordinator.")
            continue
        if text.lower() == "pair":
            send_pair()
            continue
        if send_call(text):
            print("  (structuring via Gemini - watch the coordinator window)")


if __name__ == "__main__":
    main()
