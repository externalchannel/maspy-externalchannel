"""
gemini_adapter.py
==================
Phase 6.2 of the experiment plan — LLM API (D10): free text -> structured incident.

Generic external service (D10): it takes no part in deliberation, it only structures
data — the same framing as the plan. Out of scope (Section 2.1 of the plan, the LLM's
negative scope): answer quality, comparison between models, prompt engineering as an
object of study, any participation of the LLM in deliberation or coordination.

Requires the GEMINI_API_KEY environment variable — never hardcoded here nor in any other
file of this project (general rule: API keys are not written in by me, only read from the
environment/file by the code itself). Get a key at https://aistudio.google.com/apikey.
Two ways to configure it:

    1) Environment variable in the terminal (valid only for that window):
       PowerShell:  $env:GEMINI_API_KEY = "your-key-here"
       cmd.exe:     set GEMINI_API_KEY=your-key-here

    2) A .env file in this same folder (Maspy/.env, one line:
       GEMINI_API_KEY=your-key-here) — loaded automatically by _load_dotenv() below,
       with no extra library. Never committed — covered by the .gitignore at the root
       of experimento2/.

Verification status: implemented from the official REST API reference
(generateContent, https://ai.google.dev/api/generate-content — consulted on 2026-08-28),
using responseSchema for structured JSON output. **Run live** since 09/07, in full
demonstrations and in the free-text input batteries.
"""

import json
import os
import time

import requests


def _load_dotenv() -> None:
    """Reads Maspy/.env (if it exists) and injects its variables into the process
    environment — only for keys not yet defined (an environment variable set by hand
    always takes precedence over the file). A deliberately minimal parser (no new
    dependency): one KEY=VALUE line at a time, ignoring blank lines and comments (#)."""
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.isfile(env_path):
        return
    with open(env_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            os.environ.setdefault(key, value)


_load_dotenv()

# Measured on 2026-09-07, with the demonstration's own call: gemini-3.6-flash answered in
# 5 s, gemini-3.5-flash-lite in 29 s, and gemini-3.5-flash was returning a sustained 503
# (three attempts, 35 s just to fail) — which is what brought down step 1 of the
# demonstration twice. Hence the order: the first one to answer wins.
MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.6-flash")
FALLBACK_MODELS = [
    m.strip()
    for m in os.environ.get(
        "GEMINI_FALLBACK_MODELS",
        # Includes the default itself: whoever pinned GEMINI_MODEL in .env (which is the
        # case here) must not lose the models the measurement showed to be healthy.
        "gemini-3.6-flash,gemini-3.5-flash-lite,gemini-3.5-flash",
    ).split(",")
    if m.strip()
]


def _url(model: str) -> str:
    return f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


# Which model answered the LAST successful call. It exists so the interpretation record
# can note, per call, who produced that structure: with the fallback chain, it is not
# always the preferred model, and evidence that does not say which model answered is not
# reproducible.
LAST_MODEL: str = ""
# How many attempts the LAST successful call needed (1 = answered at once). Recorded by
# the plan trace of the series, so that a 503 that was retried is visible in the evidence.
LAST_ATTEMPTS: int = 0
# Every HTTP attempt of the LAST call, successful or not: model, outcome (the HTTP status,
# "timeout" or the name of the network error) and seconds. Recorded by the plan trace. It
# exists because the error message of a failed call names only the LAST model's error: in
# the series of 2026-11-12 that read "429" for calls whose first model had answered 503
# or timed out, and the cause could only be found from the provider's own usage panel.
LAST_TRIES: list = []


def _post(model: str, api_key: str, body: dict):
    """One HTTP attempt, recorded in LAST_TRIES whatever its outcome."""
    start = time.perf_counter()
    try:
        # Key in the header, not in the URL (query param "?key=") — a real finding: when
        # the call fails, requests.RequestException includes the full URL in the error
        # message, and that message ends up in logs and terminals that may be pasted
        # elsewhere (it happened in one session). x-goog-api-key keeps the key out of
        # anything that captures the request URL.
        resp = requests.post(
            _url(model),
            headers={"x-goog-api-key": api_key},
            json=body,
            timeout=TIMEOUT_S,
        )
    except requests.RequestException as exc:
        outcome = "timeout" if isinstance(exc, requests.Timeout) else type(exc).__name__
        LAST_TRIES.append({"model": model, "outcome": outcome,
                           "s": round(time.perf_counter() - start, 1)})
        raise
    LAST_TRIES.append({"model": model, "outcome": resp.status_code,
                       "s": round(time.perf_counter() - start, 1)})
    return resp


def _model_chain() -> list:
    """The preferred one first, without repeats — whoever sets GEMINI_MODEL keeps the
    fallback."""
    chain = [MODEL] + [m for m in FALLBACK_MODELS if m != MODEL]
    return chain


BASE_URL = _url(MODEL)
# 15 s timed out in a real run (the connection completed, only the answer took longer
# than that) — raised to give slower reasoning models some slack. Adjustable through the
# environment if still not enough.
TIMEOUT_S = int(os.environ.get("GEMINI_TIMEOUT_S", "45"))
# Attempts on the LAST model of the chain — on the others it is a single one, because
# switching models costs less and solves more than insisting (see the comment in the
# loop). The wait doubles after each attempt (3 s, 6 s, 12 s...). With the default of two
# attempts that is the single 3 s wait it always was. The series of ten runs uses ONE model
# with no fallback (docs/series-protocol.md), so there is nowhere to switch to: its first
# pilot lost two calls in a row to a 503 on both attempts, and the runner raises the
# attempts through the environment.
ATTEMPTS_503 = int(os.environ.get("GEMINI_ATTEMPTS", "2"))
RETRY_WAIT_S = float(os.environ.get("GEMINI_RETRY_WAIT_S", "3"))
# The longest wait a 429 may ask for and still be waited (per-minute limit); longer means
# the daily quota, and the call moves to the next model.
RATE_WAIT_MAX_S = 60.0


def _retry_delay_s(resp) -> "float | None":
    """The wait a 429 asks for, from its RetryInfo detail ("45s"), in seconds."""
    try:
        for detail in resp.json().get("error", {}).get("details", []):
            delay = detail.get("retryDelay")
            if isinstance(delay, str) and delay.endswith("s"):
                return float(delay[:-1])
    except (ValueError, AttributeError):
        pass
    return None

INCIDENT_SCHEMA = {
    "type": "object",
    "properties": {
        # This field exists because the PREVIOUS schema had no way to say "this is not an
        # incident": the four fields were mandatory, so any text was forced into the
        # incident format. Measured on 09/09 with the real coordinator: a greeting, a
        # compliment, a billing complaint, a nonsense text and even an EMPTY STRING opened
        # work orders in JaCaMo and went to auction in JADE.
        #
        # Checking for an empty field is not enough. Four of the five came back with
        # type='', but the billing complaint came back with type='bill_dispute' -- a
        # plausible, well-formed category, and outside the power-grid domain. An
        # emptiness heuristic would let through precisely the most realistic case. That
        # is why the literal is explicit and mandatory, not inferred.
        "is_incident": {
            "type": "boolean",
            "description": "true ONLY if the message reports an incident on the urban "
                            "power grid that requires field intervention. false for a "
                            "greeting, question, compliment, billing complaint, matter "
                            "for another department, nonsense text or empty message. "
                            "ATTENTION: a message can be an angry complaint and still "
                            "report an incident. If the text describes a physical problem "
                            "on the grid, is_incident is true however much the tone is "
                            "one of grievance; false only when there is no grid problem "
                            "to attend to.",
        },
        "type": {
            "type": "string",
            "description": "incident category (e.g. branch_on_wire, damaged_pole, "
                            "exposed_wiring, power_outage)",
        },
        "location": {
            "type": "string",
            "description": "address or location reference mentioned in the text",
        },
        "description": {
            "type": "string",
            "description": "short summary of the incident, in the original text",
        },
        # Until 09/10 this field had ONLY the enum, without a single line of criterion --
        # and the result, measured: 7 of the 9 incidents came back "high", including
        # "damaged pole; location=...", which carries no severity information at all.
        # Without a criterion, the model chose "high" when in doubt, and the domain rule
        # discriminated less than the design assumed. Worse: the same kind of text (a
        # branch touching the wiring) came back "medium" in one run and "high" in another.
        #
        # The criteria below are DOMAIN criteria -- risk to people -- not SYSTEM criteria.
        # The model is deliberately not told that "high triggers the standby team": that
        # would make it take part in coordination, against the scope of D10 (an external
        # service that only structures data). The risk -> team mapping stays entirely in
        # the agent.
        "urgency": {
            "type": "string",
            "enum": ["low", "medium", "high"],
            "description": (
                "severity by TWO things: the risk to people AND the criticality of who "
                "is left without power. "
                "high, for IMMEDIATE PHYSICAL RISK: a person in contact or trapped; a "
                "FALLEN pole or a conductor on the ground on a public road, within reach "
                "of passers-by; fire, sparks or electric arcing in progress. "
                "high, for CRITICALITY OF THE OUTAGE, even without physical risk: a power "
                "outage at a priority consumer (hospital, emergency room, urgent care "
                "unit, fire station, water treatment plant) OR affecting a wide area "
                "(a neighbourhood, downtown, a region, the whole city). "
                "medium: potential risk, without immediate exposure — a pole leaning or "
                "damaged but STANDING and with intact wires, a branch touching a wire, a "
                "low wire but out of reach; and a localized power outage, at one address, "
                "one block or of unstated extent. "
                "low: no risk and no interruption of supply — any street lighting problem "
                "(burnt-out lamp, damaged fixture or one with a loose part), a request for "
                "cosmetic or scheduled maintenance. "
                "If the message does NOT carry enough information to establish immediate "
                "risk or criticality, use medium — not high."
            ),
        },
    },
    "required": ["is_incident", "type", "location", "description", "urgency"],
}

SYSTEM_PROMPT = (
    "You receive messages sent by residents to an electricity utility. "
    "First decide whether the message reports an incident on the urban power grid "
    "that requires field intervention (branch on a wire, damaged pole, exposed "
    "wiring, power outage, etc.).\n\n"
    "If it does NOT — greeting, question, compliment, billing complaint, matter for "
    "another department, nonsense text or empty message — answer with "
    "is_incident=false, urgency=\"low\" and the other fields "
    "empty. Do not force the message into the incident format.\n\n"
    "If it DOES, answer with is_incident=true and extract the requested fields, "
    "without inventing information that is not in the text. If a field cannot be "
    "determined, use an empty string.\n\n"
    "When classifying urgency, follow the field's criteria and judge by what the "
    "message DESCRIBES, not by the writer's tone: alarm, capital letters, repetition "
    "or complaints about delay do not raise the severity by themselves. Reserve "
    "\"high\" for immediate risk to people. When in doubt, use \"medium\"."
)


class GeminiUnavailableError(Exception):
    """Raised when the key is not configured or the call fails — a deliberate decision:
    do not mask the failure with an invented "sensible" value, so as not to contaminate
    the resulting belief with data not traceable to the real source."""


def structure_incident(free_text: str) -> dict:
    """Calls the Gemini API to structure a free-text call (Phase 0, 0.1.2 step 2).
    Returns a dict with is_incident/type/location/description/urgency.

    Raises GeminiUnavailableError if GEMINI_API_KEY is not set, the network call fails,
    or the answer comes in an unexpected format.
    """
    LAST_TRIES.clear()
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise GeminiUnavailableError(
            "GEMINI_API_KEY is not set in the environment — configure it before using "
            "free-text input (see this file's docstring)."
        )

    body = {
        "contents": [
            {"role": "user", "parts": [{"text": f"{SYSTEM_PROMPT}\n\nMessage: {free_text}"}]}
        ],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": INCIDENT_SCHEMA,
        },
    }

    # Two layers of tolerance, in order of what costs less:
    #
    #   1. a short retry on the SAME model, for the truly transient — 503 (model
    #      overloaded) and read timeout. The timeout joined in here after bringing down a
    #      demonstration step: the connection completed and the answer did not arrive in
    #      45 s, with the same text that had worked minutes before;
    #   2. SWITCHING MODELS, when the preferred model is unavailable in a sustained way.
    #      That was the case measured on 09/07: three attempts on gemini-3.5-flash, 35 s,
    #      all 503, while gemini-3.6-flash answered in 5 s. Insisting did not help;
    #      switching did.
    #
    # A 404 also triggers a switch: it means "this model does not exist for this key",
    # and the next one in the chain may exist. Other 4xx end the attempt on that model.
    last_error: Exception | None = None
    chain = _model_chain()
    for model in chain:
        # Insisting only makes sense when there is nowhere else to go. While there is an
        # alternative, switching models is cheaper AND more effective than repeating: the
        # 09/07 measurement showed an overloaded model's 503 taking 35 s just to come
        # back, while another model answered in 5 s. With two attempts on every model in
        # the chain, a successful structuring once took 125 s.
        attempts = ATTEMPTS_503 if model == chain[-1] else 1
        for attempt in range(attempts):
            try:
                # Key in the header, never in the URL: see _post.
                resp = _post(model, api_key, body)
                # A 429 asking for a SHORT wait is the per-minute limit of the free tier:
                # waiting is cheaper than switching, and the next model may be over its
                # own daily quota. Waited once per model. A 429 asking for hours is the
                # daily quota: it falls through to the switch, as before. Seen in the
                # second pilot of the series (2026-10-14): five calls in 37 s, a 429 on
                # gemini-3.5-flash-lite that answered again a minute later.
                if resp.status_code == 429:
                    delay = _retry_delay_s(resp)
                    if delay is not None and delay <= RATE_WAIT_MAX_S:
                        time.sleep(delay + 1)
                        resp = _post(model, api_key, body)
                if resp.status_code == 503 and attempt < attempts - 1:
                    time.sleep(RETRY_WAIT_S * 2 ** attempt)
                    continue
                resp.raise_for_status()
                data = resp.json()
                answer_text = data["candidates"][0]["content"]["parts"][0]["text"]
                global LAST_MODEL, LAST_ATTEMPTS
                LAST_MODEL = model
                LAST_ATTEMPTS = attempt + 1
                if model != MODEL:
                    # The switch cannot be silent: whoever reads the log needs to know
                    # which model produced the structure that became a belief.
                    print(f"[LLM] {MODEL} unavailable; structured by {model}.",
                          flush=True)
                return json.loads(answer_text)
            except requests.Timeout as e:
                last_error = e
                if attempt < attempts - 1:
                    time.sleep(RETRY_WAIT_S * 2 ** attempt)
                    continue
                break
            except requests.RequestException as e:
                last_error = e
                break
            except (KeyError, IndexError, json.JSONDecodeError) as e:
                raise GeminiUnavailableError(
                    f"Unexpected answer from the Gemini API ({model}): {e}"
                ) from e

    raise GeminiUnavailableError(
        f"Gemini API call failed; models tried: {', '.join(chain)}. "
        f"Last error: {_without_key(last_error)}"
    ) from last_error


def _without_key(exc: Exception) -> str:
    """Removes any GEMINI_API_KEY value still present in the error message — an extra
    layer, on top of no longer sending the key in the URL (see the comment above)."""
    msg = str(exc)
    key = os.environ.get("GEMINI_API_KEY", "")
    if key:
        msg = msg.replace(key, "***REDACTED***")
    return msg
