# Official series 2026-11-13: result

Protocol: revision 2 of `docs/series-protocol.md`, registered on 2026-11-13 21:56:44 -0300 in
`docs/REGISTRO.md` (18 files). Run on 2026-11-13, 21:57:03 to 23:46:00, by `run_series.py` in this
folder. Network: Wi-Fi, JaCaMo address 10.0.0.171 in every attempt (protocol §3). Analysis by the
registered `series_analysis.py` (`analysis/summary.txt`, `analysis/runs.json`).

Integrity: before the first attempt and after each attempt, the 18 registered files matched the
registration (`run_series_progress.txt`). They were checked again after the analysis: 18 of 18
match. All ten `run.json` record the same scenario hashes, which are the registered ones, and the
same `components` (package versions and jar hashes).

Before the series, on the same day, no call was made to Gemini (rule 2.7). Only the offline
batteries without P7 ran: `runs/validate_no_p7_20261113.txt`, PROTOCOL MET.

## Set (rule 2.2)

**10 attempts, 10 concluded, 0 inconclusive.** The series closed at the tenth concluded run. None
of the 5 extra attempts was needed.

| Attempt | Start (local) | Classification | Received / without outcome | Link met / not met | Delivered to SPADE / JADE | Gemini calls / failures | Plans |
|---|---|---|---|---|---|---|---|
| 1 | 21:57 | concluded | 50 / 0 | 50 / 0 | 5 / 7 | 14 / 0 | 7 |
| 2 | 22:08 | concluded | 50 / 0 | 50 / 0 | 5 / 7 | 14 / 0 | 7 |
| 3 | 22:19 | concluded | 50 / 0 | 50 / 0 | 5 / 7 | 14 / 0 | 7 |
| 4 | 22:30 | concluded | 50 / 0 | 50 / 0 | 5 / 7 | 14 / 0 | 7 |
| 5 | 22:41 | concluded | 50 / 0 | 50 / 0 | 6 / 6 | 14 / 0 | 7 |
| 6 | 22:54 | concluded | 50 / 0 | 50 / 0 | 5 / 7 | 14 / 0 | 7 |
| 7 | 23:05 | concluded | 50 / 0 | 50 / 0 | 5 / 7 | 14 / 0 | 7 |
| 8 | 23:15 | concluded | 50 / 0 | 50 / 0 | 5 / 7 | 14 / 0 | 7 |
| 9 | 23:25 | concluded | 50 / 0 | 50 / 0 | 5 / 7 | 14 / 0 | 7 |
| 10 | 23:35 | concluded | 50 / 0 | 50 / 0 | 6 / 6 | 14 / 0 | 7 |

Columns:

- **Received / without outcome**: the coordinator's own messages received.
- **Delivered to SPADE / JADE**: the MASPY → SPADE and MASPY → JADE crossings.

Coverage was 7/7 in every attempt. Time between enqueue and dequeue (`analysis/summary.txt`):

- median per attempt from 0.109 to 0.164 ms;
- median over the 500 deliveries 0.141 ms;
- maximum per attempt up to 0.514 ms, except attempt 6, with 7.69 ms.

(Corrected on 2026-11-15. The first version of this file said "median 0.13 to 0.16 ms, maximum
under 0.4 ms", from a reading of attempt 1 only.)

## Replacement criterion (`docs/replacement-criterion.md`)

| Item | Result | Met |
|---|---|---|
| 1. Minimum criteria (coverage 7/7, without outcome 0, link not met 0) in every attempt | 10 of 10 | yes |
| 2. No reply deadline expired, no discard, in the concluded runs | 0 boundary events in all 10 | yes |
| 3. Zero error lines in the four platforms' outputs, concluded runs | 0 in all 10 (coordinator, JaCaMo, JADE, SPADE) | yes |
| 4. No attempt lost to a platform or the channel | 0 | yes |
| 5. Ten concluded runs within fifteen attempts | **10 in 10** | yes |

**The criterion is met in all five items.** Under the author's decision of 2026-11-11, the native
version may replace the qualification version in the dissertation. When that happens is the
author's decision; the "dissertation untouched until the examining board" note applies.

## Reported only (not part of the criterion)

**Language model.** There were 140 calls (14 per attempt), all to `gemini-3.5-flash-lite`. Every
one was answered on its first try, HTTP 200, per the `tries` records in `plan_trace.jsonl`. No
retry, no failure, no other model. The time per call had a median of 1.2 s and a maximum of 2.9 s.

**Driver.** There was no driver timeout in any attempt. Phase 6 waited for a refusal only when one
could come (revision 2), and the refusal path (D5) appeared twice in every attempt (INC-0004 and
INC-0010).

**Plans exercised.** Seven in all 10 attempts:

- Plan A;
- Plan B high without standby;
- Plan B medium;
- Plan B low;
- denial held (D6);
- refusal and re-deliberation (D5);
- not an incident.

**Only variation between attempts.** The text "A truck tore down the power lines." (INC-0014) came
back with different urgency:

- "medium" in 8 attempts, which leads to Plan B medium via JADE;
- "high" in attempts 5 and 10, which leads to Plan A via SPADE.

This variation explains the 5/7 versus 6/6 split in deliveries to SPADE and JADE. Every other text
had the same urgency and the same path in all ten attempts.

**Comparison with revision 1** (`../series-20261112/RESULT.md`): 8 concluded in 15 attempts, all 7
inconclusive by the Gemini service, and driver timeouts in 6 attempts. Revision 2 had none of
these. The network differs between the two series (SENAI versus this Wi-Fi), and so does the time
of day (morning versus night). Neither series can isolate the effect of either factor.

## Note on the registered analysis (found on 2026-11-17)

`series_analysis.py` counts "MASPY -> JADE" only through the destination `jade_provider`, which
carries the call for proposals (`cfp`). The coordinator's acceptances (`accept-proposal`, destination
`jade_award`) are not counted. The program was written for the earlier version, where a bridge
accepted the proposals inside JADE.

As a result, `analysis/crossings.pdf` shows 7 messages sent to JADE per attempt (6 in attempts 5
and 10), while the boundary logs have 14 (12).

The coverage criterion is not affected: it only requires that some message was sent to JADE, and
one was sent in every attempt. The author decided to keep the figure as the registered program
drew it and to declare the omission in the dissertation, in the source line of the figure.

## Note on the summary line of `boundary_report.txt` (found on 2026-11-18)

The summary line "Messages out" of the ten archived `boundary_report.txt` is wrong. It reads
"10 answered 2xx, 19 failed or refused by the destination" (18 in runs 5 and 10). There was no
failed send in any run: the boundary logs have no send with the outcome `failure`.

The cause is in `Maspy/boundary_report.py`, which counted as a failure every outcome not starting
with "HTTP 2". The native transports record their successes differently: "status 200 (remote ACC
accepted; not proof the agent understood)" for JADE and "sent to xmpp server" for SPADE. The
entries of each report, message by message, are correct; only the summary line is affected.

The script is not one of the 18 registered files, and neither the analysis nor the dissertation
uses this line. It was corrected on 2026-11-18: a failure is now only the outcome `failure`.
Regenerated from the archived logs, the line reads "29 handed over (HTTP 2xx, ACC 200 or XMPP
server), 0 failed or refused" (28 in runs 5 and 10). The author decided to keep the archived
reports as they are and to record the correction here.

## Complementary analysis (made on 2026-12-22, after the series)

This analysis is not part of the registered protocol and changes none of its results. The
registered rule (protocol §5.3) links each delivery to the start of a plan by agent, name, values
and timestamps. `Maspy/series_complementary.py` reads the same archived records and checks two
points the rule leaves open:

- **One candidate**: 500 of the 500 deliveries have exactly one plan start that satisfies the rule.
- **Source**: in 500 of the 500, the source the plan received equals the origin recorded at the
  entry (JADE 136, JaCaMo 110, SPADE 114, operator 140; for the operator, the origin is the source
  declared in the route).

An equal source shows that the origin reached the plan unchanged, not that it is authentic: 136
entries (JADE) are authenticated by the transport and 364 are self-declared.

The program fails if a run is missing or added, if a total differs from `analysis/runs.json`, or
if that file is missing. From the `incidents` folder:

```
python Maspy/series_complementary.py --self-test
```

## Files in this folder

- `run-01` to `run-10`: each holds `run.json`, the four platforms' outputs and stderr, `driver.*`,
  `boundary_log.jsonl`, `boundary_report.txt`, `plan_trace.jsonl` and `measure_c1.txt`.
- `analysis/`:
  - `summary.txt`, `runs.json`;
  - `incidents.csv`, `llm_stability.csv`, `table13.csv`;
  - `crossings.*`, `queue.*`.
- `run_series.py`, `run_series_progress.txt`, `run_series_console.txt`.
