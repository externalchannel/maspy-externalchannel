# Official series 2026-11-12: result

Protocol: revision 1 of `docs/series-protocol.md`, registered on 2026-11-11 13:55 -0300; protocol and
registration are kept as `docs/historico/series-protocol-nativo-rev1.md` and
`docs/historico/REGISTRO-rev1.md` (revision 2 replaced them on 2026-11-13).
Run on 2026-11-12, 08:04:55 to 11:24:01, by `run_series.py` in this folder. Network: SENAI
(JaCaMo address 172.16.1.140 in every attempt). Analysis by the registered `series_analysis.py`
(`analysis/summary.txt`). Before the first attempt and after each attempt, the 16 registered files
matched the registration, and every run recorded the registered scenario hashes.

## Set (rule 2.2)

15 attempts (10 plus the 5 extra allowed), **8 concluded**, 7 inconclusive. The ten concluded runs
were not reached; under rule 2.2 the series closes with the 8 concluded runs.

| Attempt | Classification | Received / without outcome | Link met / not met | Gemini failures (HTTP) |
|---|---|---|---|---|
| 1 | concluded | 50 / 0 | 50 / 0 | 0 |
| 2 | concluded | 53 / 0 | 53 / 0 | 0 |
| 3 | concluded | 54 / 0 | 54 / 0 | 0 |
| 4 | concluded | 51 / 0 | 51 / 0 | 0 |
| 5 | inconclusive (2.4) | 50 / 0 | 50 / 0 | 1 (503) |
| 6 | concluded | 51 / 0 | 51 / 0 | 0 |
| 7 | inconclusive (2.4) | 50 / 0 | 50 / 0 | 1 (503) |
| 8 | concluded | 53 / 0 | 53 / 0 | 0 |
| 9 | inconclusive (2.4) | 46 / 0 | 46 / 0 | 2 (429) |
| 10 | concluded | 57 / 0 | 57 / 0 | 0 |
| 11 | inconclusive (2.4) | 44 / 0 | 44 / 0 | 2 (429) |
| 12 | inconclusive (2.4) | 48 / 0 | 48 / 0 | 1 (429) |
| 13 | inconclusive (2.4) | 50 / 0 | 50 / 0 | 2 (429) |
| 14 | concluded | 55 / 0 | 55 / 0 | 0 |
| 15 | inconclusive (2.4) | 52 / 0 | 52 / 0 | 1 (429) |

Diagnosis of the 7 inconclusive attempts: in each, one or two calls failed on both models
(`gemini-3.5-flash-lite`, then `gemini-3.6-flash`). Attempts 5 and 7: HTTP 503 Service
Unavailable. Attempts 9, 11, 12, 13 and 15: HTTP 429 Too Many Requests, intermittent (attempts 10
and 14, between them, had no failure). The only error lines in those attempts are the
coordinator's own reports of these failures (2 per failed call).

The HTTP code above is the error of the **last** model tried (`gemini-3.6-flash`); the records do
not keep the first model's error. Per the plan traces, 210 calls were made (14 per attempt):
188 answered by `gemini-3.5-flash-lite`, 12 by the fallback `gemini-3.6-flash` (two of them after
29 s and 48 s, close to the 45 s timeout on the first model), 10 failed. The author's Google AI
Studio usage panel (screenshot shown on 2026-11-12) has about 250 requests in the series window
(03:00 to 06:30, UTC-8) and errors mostly 503 ServiceUnavailable (about 33), with about 8
429 TooManyRequests, which matches the 8 failed calls whose last error was a 429. The panel does
not split errors by model. Its rate-limit table for the day (free tier) shows
`gemini-3.6-flash` at **29 / 20 requests per day** (RPM 3 / 5) and `gemini-3.5-flash-lite` at
210 / 500 per day (RPM 5 / 15): the 429s are the fallback model's **daily limit of 20 requests**,
used up by the fallbacks and retries that followed the first model's 503s and slow answers.
From then on (attempt 9 onward), a call the first model did not answer had no working fallback. No attempt was inconclusive
because of a platform, the channel or the environment.

## Replacement criterion (`docs/replacement-criterion.md`)

| Item | Result | Met |
|---|---|---|
| 1. Minimum criteria (coverage 7/7, without outcome 0, link not met 0) in every attempt | 15 of 15 | yes |
| 2. No reply deadline expired, no discard, in the concluded runs | 0 boundary events in all 15 attempts | yes |
| 3. Zero error lines in the four platforms' outputs, concluded runs | 0 in all 8 (coordinator, JaCaMo, JADE, SPADE) | yes |
| 4. No attempt lost to a platform or the channel | 0 | yes |
| 5. Ten concluded runs within fifteen attempts | **8** | **no** |

**The criterion is not met**, by item 5 only; the cause is the language-model service (rule 2.4),
which items 1 to 4 do not count against the channel. Under the criterion, what to do next is the
author's decision.

## Reported only (not part of the criterion)

- Calls answered by the fallback model: 0 to 3 per attempt.
- Driver timeout in phase 6 (the refusal that drops the team belief) in attempts 3, 5, 7, 8, 10
  and 15: each of them shows one refusal path (D5) fewer than the attempts without the timeout,
  that is, the returned urgency led that text to a path without the refusal (seen in attempt 3:
  INC-0004 returned "medium", Plan B medium). No reply was missing (item 2). The qualification series had the same timeout in
  10 of its 12 attempts.
- Plans exercised: 7 in 12 attempts, 6 in attempts 9, 12 and 15.
