# Replacement criterion (internal; not part of the dissertation)

**Author's decision, 2026-11-11.** If the native series works **equal to or better than** the
series currently in the dissertation, the native version replaces it and the text is adjusted;
the reader is not told about the earlier version. This file fixes, **before the first official
run**, what "equal or better" means, so that the decision is not made after looking at the data.
It is registered together with the protocol (`REGISTRO.md`).

## Reference

The series in the dissertation: ten concluded runs in twelve attempts (one inconclusive by an
environment failure, one by a Gemini call that failed). Per concluded run, from its analysis
(`maspy-externalchannel/experimento2/docs/evidence/series-20261014/analysis/summary.txt`):

| Measure | Reference value |
|---|---|
| Minimum integration criteria (coverage 7/7, without outcome 0, link "not met" 0) | met in every attempt |
| Reply deadlines expired | 0 in every run |
| Discards | 0 in every run |
| Error lines in the four platforms' outputs (`error`, `exception`, `traceback`) | 0 in every run |
| Attempts lost to a platform or to the channel | 0 |

## Criterion

The native series is **equal or better** when **all** of the following hold:

1. The minimum integration criteria of the protocol (§5) are met in **every** attempt.
2. **No reply deadline expired** and **no discard** in any concluded run.
3. **Zero error lines** in the four platforms' outputs in every concluded run.
4. **No attempt** is inconclusive or fails because of a platform or of the channel (inconclusive
   attempts by the Gemini service or by the environment, under the protocol's rules 2.4 and 2.5,
   do not count against it, as in the reference).
5. The set closes with **ten concluded runs** within the protocol's limit of fifteen attempts.

## Not part of the criterion (reported only)

Measures that depend on the language-model service and not on the channel or the platforms:
calls answered by the fallback model, the urgency and type returned, which paths appeared, and
driver timeouts that follow from a different path chosen because of the returned urgency. A
driver timeout with a missing reply is not in this group: it shows up as an expired deadline
(item 2).

## If the criterion is not met

The result is recorded measure by measure, with the diagnosis. What to do then (keep the current
version, investigate and run again under a new revision of the protocol, or other) is the
author's decision at that moment.
