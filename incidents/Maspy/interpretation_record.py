# -*- coding: utf-8 -*-
"""Record of how Gemini interprets free-text calls.

Not a test with a verdict: it sends a set of texts and records the structure returned for each
one, for inspection.

Usage: python interpretation_record.py [number of texts]
"""
import csv
import os
import sys
import time
from datetime import datetime

import gemini_adapter as G

# Texts chosen to cover different situations, not to be easy.
TEXTS = [
    ("typical",
     "there is a fallen pole blocking the main street"),
    ("typical, another type",
     "there is exposed wiring near the school, very dangerous"),
    ("no explicit location",
     "a wire from the grid fell and it is throwing sparks"),
    ("informal, with typos",
     "hey, the pole on the corner is crookedd and the wire is way too low"),
    ("long report full of context",
     "good afternoon, i live here on flores street number 250 and since last night "
     "after that storm a big branch from the tree on the sidewalk has been touching "
     "the power lines, it makes noise when the wind blows and i am afraid it will "
     "catch fire, i have called twice and nobody came"),
    ("apparent low urgency",
     "the street lamp in front of the market has been out for a few days"),
    ("ambiguous: may not be the utility's",
     "the power is out only in my house, the rest of the street is normal"),
    ("it is not an incident",
     "good morning, what are your opening hours?"),
    ("with the k=v format's separators",
     "damaged pole; location=street A=B, corner with the square"),
    ("explicit emergency",
     "HELP a wire fell on top of the car and there are people trapped inside"),
    # Inputs that are not incidents, to follow the `is_incident` mark.
    ("not an incident: another department",
     "my electricity bill was very high this month, I want to dispute it"),
    ("not an incident: nonsense text",
     "asdkjh asd 123 zxc qwe"),
    ("not an incident: compliment",
     "thanks for yesterday's service, you were very quick"),
    ("not an incident: empty message",
     ""),
    # Medium and low urgency, to show whether the model discriminates the urgency.
    ("clearly medium: potential risk, no exposure",
     "the pole on the street is leaning after the rain, but the wire is intact and high"),
    ("clearly low: no risk, no outage",
     "the light fixture in the square has had a loose cover for weeks"),
    # Tone x substance: alarm, capital letters and complaints about delay about a fact that,
    # as described, is of low severity. It is the case that separates "judged by the text"
    # from "judged by the tone".
    ("alarmed tone about a minor fact",
     "URGENT!!! i've called THREE times and nobody fixes the burnt-out street lamp on "
     "my street, this is outrageous, i demand action NOW"),
    ("power outage in the block",
     "the power has been out in the whole block since 2 pm, nobody can tell us anything"),
    ("no severity information",
     "damaged pole on acacia street"),
    ("criticality: priority consumer",
     "The city hospital has no power supply."),
    ("criticality: whole city",
     "The whole city has no power supply."),
    ("criticality: wide region",
     "Downtown has no power supply."),
    # The counterpoint, which stops the new rule from turning every power outage into high:
    # a single consumer still stays medium or low.
    ("power outage at a single consumer",
     "the power is out only in my house, the rest of the street is normal"),
]


def notes(text: str, r: dict) -> list:
    """Mechanical signals worth the human eye. They do not judge correctness."""
    obs = []
    if "is_incident" not in r:
        obs.append("no is_incident field")
    marked = bool(r.get("is_incident", True))

    # An empty field is only a signal when the message WAS marked as an incident. In a
    # non-incident, empty `type` and `location` are the correct behaviour -- flagging them
    # would fill the record with misleading "!", precisely on the lines that matter.
    for field in ("type", "location", "description", "urgency"):
        if field not in r:
            obs.append(f"no {field} field")
        elif not str(r.get(field, "")).strip() and marked:
            obs.append(f"empty {field}")

    # Inconsistency between the mark and the content: it is the signal that most deserves
    # the human eye, because it is where the classification probably went wrong.
    if not marked and str(r.get("type", "")).strip():
        obs.append(f"marked as a NON-incident but type={r.get('type')!r}")
    if marked and not str(r.get("type", "")).strip():
        obs.append("marked as an incident but without a type")
    # The enum comes from the very schema the adapter sends to Gemini: it is the only source
    # of truth about what the model is allowed to return.
    enum = G.INCIDENT_SCHEMA["properties"]["urgency"]["enum"]
    urg = str(r.get("urgency", ""))
    if urg and urg not in enum:
        obs.append(f"urgency outside the enum {enum}: {urg!r}")
    type_ = str(r.get("type", ""))
    if " " in type_:
        obs.append("type with a space (a category is usually an identifier)")
    location = str(r.get("location", ""))
    if location and location.strip().lower() == text.strip().lower():
        obs.append("location repeats the whole text")
    if len(location) > 60:
        obs.append(f"location too long ({len(location)} chars)")
    return obs


def main() -> None:
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else len(TEXTS)
    cases = TEXTS[:limit]

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "logs")
    os.makedirs(folder, exist_ok=True)
    target = os.path.join(folder, f"interpretation_{stamp}.csv")

    print("=" * 78)
    print("  INTERPRETATION RECORD -- free text -> structure")
    print(f"  preferred model: {G.MODEL}")
    print(f"  chain          : {', '.join(G._model_chain())}")
    print(f"  cases          : {len(cases)}")
    print("  NO pass criterion: this is a record, not a test.")
    print("=" * 78)

    rows = []
    for label, text in cases:
        t0 = time.perf_counter()
        try:
            r = G.structure_incident(text)
            error = ""
        except Exception as exc:
            r, error = {}, str(exc)[:160]
        ms = (time.perf_counter() - t0) * 1000.0
        obs = notes(text, r) if not error else ["call FAILED"]

        print()
        print(f"  [{label}]")
        print(f"    input      : {text[:100]}{'...' if len(text) > 100 else ''}")
        if error:
            print(f"    ERROR      : {error}")
        else:
            print(f"    is_incident: {r.get('is_incident')!r}")
            print(f"    type       : {r.get('type')!r}")
            print(f"    location   : {r.get('location')!r}")
            print(f"    urgency    : {r.get('urgency')!r}")
            print(f"    description: {str(r.get('description'))[:80]!r}")
        print(f"    model      : {G.LAST_MODEL or '-'}   ({ms:.0f} ms)")
        if obs:
            for o in obs:
                print(f"    ! {o}")

        rows.append({
            "label": label,
            "input_text": text,
            "is_incident": r.get("is_incident", ""),
            "type": r.get("type", ""),
            "location": r.get("location", ""),
            "urgency": r.get("urgency", ""),
            "description": r.get("description", ""),
            "model": G.LAST_MODEL,
            "ms": round(ms),
            "error": error,
            "notes": " | ".join(obs),
        })

    with open(target, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    print()
    print("=" * 78)
    print(f"  Record saved to: {os.path.abspath(target)}")
    print()
    print("  How to read it: TWO columns enter MASPY's deliberation.")
    print("    is_incident  decides whether there will be action in the world -- false ends")
    print("                 without opening a work order, dispatching a team or an auction (P7);")
    print("    urgency      decides the path, when there is action: high dispatches the")
    print("                 standby team, medium and low go to the market.")
    print()
    print("  How adequate each interpretation is to the domain is the judgement of someone")
    print("  who knows the utility -- this record provides the evidence, not the verdict.")
    print("  The verdict on the GUARD (given the mark, the agent acts right) lives in P7,")
    print("  in check_free_text_input.py, and does not depend on this record.")
    print("=" * 78)


if __name__ == "__main__":
    main()
