# Series protocol — ten full runs of the incident scenario (C1)

**Status: DRAFT (2026-11-11). Not registered.** It becomes the registered protocol when the file
`REGISTRO.md` (§11) is written next to it. **No official run starts before that.** Any later change
goes in a new revision and is declared next to the results.

Tags: `[DECIDED]` the author's choice, fixed at registration; `[PILOT]` calibrated in the pilots;
`[AT RUN]` recorded by each run.

The series is **descriptive**: it has no pass criterion for the domain behaviour of the scenario.
It has **minimum integration criteria**, which are coverage and treatment criteria (§5).

---

## 1. Purpose and what the series can and cannot claim

| | |
|---|---|
| Question served | QA1, QA2 and QA3 of the dissertation, with the three real platforms (JaCaMo, SPADE, JADE) and the operator in one flow, each platform reached through **its own official communication mechanism**: JaCaMo by the Jason `.send` to a URL (jacamo-rest), SPADE by its XMPP messaging, JADE by its FIPA HTTP-MTP. No integration code written for MASPY runs on the platforms' side. |
| What it can claim | That, under the documented conditions, every planned platform × direction was (or was not) exercised; that every message received had a recorded outcome; that each delivered structure fired a plan of the agent. Also, descriptively, how the paths and the LLM classification varied between runs. |
| What it cannot claim | Performance (single machine, no load, no comparison). Correctness of the LLM interpretation (human judgement, not measured here). Statistical generalization (10 runs, no inference). Physical distribution. Anything about MAS other than the three. |

## 2. The set of runs

| # | Item | Decision |
|---|---|---|
| 1 | **Unit** | One run = the four platforms started in fresh processes, the script of §4 driven once, the observation window closed, the processes stopped. |
| 2 | **Size of the set** | `[DECIDED]` **Ten concluded runs**, numbered in order of execution. An attempt classified as inconclusive (rule 4) is reported with its number and diagnosis, and a new attempt is made. At most **five** additional attempts; if the ten are not reached with them, the series closes with the concluded ones and that is reported. Every attempt started after registration belongs to the record: none is discarded. |
| 3 | **Pilot** | Two pilot runs before registration (§10), to exercise the tools and the native start of the platforms. Their existence is declared next to the results; their data are not part of the series. |
| 4 | **Inconclusive attempt** | When **any** Gemini call fails after every attempt on every model of the chain (`kind: llm, ok: false` in the plan trace): the script was not carried out as planned. A platform that fails, a refusal, a timeout or a reply deadline is **not** inconclusive: it is a result and is analysed. |
| 5 | **Environment failure** | Machine sleep, process killed by the OS, network down for the whole machine, change of local network during a run (the JaCaMo address is detected once per run): documented with evidence before the data are inspected, reported, and the attempt counted as inconclusive under rule 2. |
| 6 | **Isolation** | One run at a time; nothing else running from this project; no validation batteries in parallel (P7 and P8 also use port 8080, the port of jacamo-rest). |
| 7 | **Spacing and daily capacity** | At least 2 min between runs (ports released, processes gone). Gemini 3.5 Flash-Lite allows 500 requests a day on the free tier: the ten runs and their repetitions (about 14 calls each, plus retries) fit in one day. The series starts on a day whose quota has not been used by anything else: no pilot and no `validate.py` (its battery P7 calls Gemini) on that day before the series. A run whose call fails for quota is inconclusive under rule 4. |

## 3. Fixed conditions (identical in every run)

| Factor | Value |
|---|---|
| Component | `ExternalChannel`, `experimento2/Maspy/external_channel.py`, sha256 `81f6cee5a4d8…`, checked by the runner on each run. |
| Scenario code | The files of the table below, with the SHA-256 recorded at registration in `REGISTRO.md`; the runner records the same hashes in `run.json` on each run. A run whose hashes differ from the registration is not a run of this protocol. (The repository has no version control: the hashes play the role of the revision.) |
| Machine | Intel Core i7-11390H, 16 GB, Windows 11 Education (the pilots recorded 10.0.26300), Python 3.13.2, Java 17.0.12. Recorded per run `[AT RUN]`. |
| Platforms | JaCaMo 0.10-SNAPSHOT + jacamo-rest 0.5, platform `JCMRest` (`--restPort 8080`); JADE 4.3.3 with its HTTP-MTP at `https://127.0.0.1:7778/acc` (mutual TLS by JADE's official parameters; intra-platform JICP restricted to 127.0.0.1, port 1099); SPADE 4.1.2 with its embedded XMPP server (port 5222); MASPY coordinator (HTTP 9200; HTTP-MTP ACC 127.0.0.1:9201). Started by `Maspy/series_run.py`, without windows or pauses. Java NIO workaround (`JAVA_TOOL_OPTIONS=-Djdk.net.unixdomain.tmpdir=...`). |
| Start order and waits | JaCaMo → port 8080 listening → 20 s (the Jason agent sets up the organization after the REST API) → JADE → "waiting for a CFP" in its output → coordinator → port 9200 → SPADE → its first `provider_available` delivered over XMPP. The driver starts only after that crossing. |
| Initial state | Fresh processes: no qualified electrician in JaCaMo, team free in SPADE, empty belief base, crossing counters from `I1`/`O1`. |
| Boundary log | Level `detailed`, one file per run. |
| Simulated times | `SPADE_EXECUTION_TIME_S` **120 s**: the refusal (D5) and the direct dispatch need the second call structured and authorized while the team is still busy, and a Gemini fallback can take over a minute. `FIELD_TEAM_DEADLINE_S` = 2 × that value. `JADE_DEADLINE_S` 20 s and `WORK_ORDER_DEADLINE_S` 20 s (defaults). SPADE announces its availability every 30 s while free (default). |
| JADE proposal | `[DECIDED]` The MASPY coordinator **accepts every proposal** and answers with `accept-proposal`; the provider then executes and informs. `MARKET_BUDGET` (a test-only cost ceiling) is not set. |
| FIPA subset of the channel | `[DECIDED]` **Ten acts**: `inform`, `request`, `propose`, `accept-proposal`, `reject-proposal`, `cfp`, `agree`, `failure`, `refuse` (SPADE's own refusal) and `not-understood` (a peer's "not understood" reaches the agent's failure or refusal plan instead of being discarded). |
| Security | `[DECIDED]` Mutual TLS on HTTP-MTP, and the JADE certificate trusted for `provider@jade`: crossings from it are `transport_authenticated`, and the `/jade/*` routes require it. Channel and JADE listen on 127.0.0.1. Credentials kept outside the code (`~/.maspy`). **Declared limitations:** SPADE's embedded XMPP server cannot be authenticated (its keys ship with the pyjabber package) and also listens on the machine's network address; jacamo-rest (8080) and CArtAgO (3273) listen on the network without authentication. |
| XMPP session | Whitespace keepalive every 30 s and a fixed resource (`maspy@localhost/externalchannel`): SPADE's embedded server closes a client stream idle for 60 s, and SPADE's replies go to the full JID of the request (§10, P1). |
| HTTP-MTP connections | The channel's ACC answers `Connection: close` and closes each connection after its answer, so JADE's HTTP-MTP does not keep it in its keep-alive pool (§10, P2). |
| Language-model service | Gemini **`gemini-3.5-flash-lite` first, `gemini-3.6-flash` only when it fails**: `GEMINI_MODEL=gemini-3.5-flash-lite`, `GEMINI_FALLBACK_MODELS=gemini-3.5-flash-lite,gemini-3.6-flash`, set by the runner. A call Flash-Lite cannot answer (503, 429, timeout) moves to 3.6 Flash, attempted up to 3 times, the wait doubling from 3 s; a 429 asking for a short wait (per-minute limit) is waited once on the same model before switching. The project's free-tier limits are 500 requests a day and 15 a minute for Flash-Lite, 20 a day and 5 a minute for 3.6 Flash. **A call answered by 3.6 Flash is a change of condition**, recorded per call by the plan trace and reported per run. Default generation settings, `responseSchema` as in `gemini_adapter.py`, timeout 45 s. Prompt version = sha256 of `SYSTEM_PROMPT` + `INCIDENT_SCHEMA` (`53e0441e5787…` in the pilots), recorded per run `[AT RUN]`. |
| JaCaMo address | jacamo-rest publishes on the machine's network address (`InetAddress.getLocalHost()`), not on localhost. The runner takes the same address (`gethostbyname(gethostname())`) **once** per run, pins it in `JACAMO_IP` for every process and records it in `run.json`. The network must not change during a run. |
| Inputs | The 14 texts and the order of §4, identical in every run, sent by the driver over HTTP. The electrician comes on shift by a direct POST to the work order system (it does not cross the MASPY boundary). |

Files whose hashes are registered (values at the time of this draft, the same as pilot 3):

| File | SHA-256 (first 12) |
|---|---|
| `Maspy/external_channel.py` | `81f6cee5a4d8` |
| `Maspy/incident_coordinator.py` | `6e964428be66` |
| `Maspy/xmpp_transport.py` | `352ee4f6a6f9` |
| `Maspy/fipa_mtp_transport.py` | `d8911ad55d0c` |
| `Maspy/gemini_adapter.py` | `1ed6bf0d740d` |
| `Maspy/staff_roster.py` | `10360ca12ad8` |
| `Spade/field_team.py` | `87e5aa0e045e` |
| `Jade/src/power_grid/IncidentProvider.java` | `c81dbfb1f0c8` |
| `JacamoWeb/examples/incidents/incident.jcm` | `65b6b65fcb4c` |
| `JacamoWeb/examples/incidents/work_order.asl` | `39b6b33bffa0` |
| `Maspy/series_run.py`, `series_driver.py`, `series_analysis.py`, `plan_trace.py` | `1f3073d586a6`, `ef59f0b1392c`, `ea1d87a0f882`, `41a6a9ff1c93` |

## 4. The script

Ten incident texts and four non-incident texts, chosen so that every plan of the coordinator can
be exercised: direct dispatch to the field team (Plan A), the team's refusal and re-deliberation
(D5), dispatch to the market for high urgency without a standby team, for medium and for low
urgency, the organizational denial and later authorization (D6), and the guard against messages
that do not report an incident.

The driver does **not** sleep for fixed times between phases. It watches the boundary log (and
the plan trace) and moves on when the expected event shows up, or when the phase timeout runs out
(240 s for a call to become a ticket or be refused; 240 s more than the team's simulated time for
a team's job). A phase that times out is recorded and the driver goes on to the next phase after
the team is idle again; it never aborts the run.

| Phase | Text(s) sent | Sent when | Expected path (prediction, **not** a criterion) |
|---|---|---|---|
| 1 | T1 "There is a branch touching the wiring in the central square." | start | ticket **denied** (no qualified electrician) → held |
| 2 | electrician on shift (direct POST to JaCaMo) | denial of T1 observed | JaCaMo reassesses on its own → **authorized** → Plan B medium → JADE cfp, proposal, acceptance, completion |
| 3 | N1 "good morning, what are your opening hours?" | phase 2 closed | guard: not an incident, no ticket |
| 4 | T2 "There is a fallen pole blocking the main street of the city." | team idle (a `provider_available` after its last completion, or the initial one) | high + team available → **Plan A** → delegation to SPADE |
| 5 | T3 "There is exposed wiring near the school, very dangerous." | delegation of T2 observed | team busy → SPADE **refuses** (FIPA `refuse`) → coordinator drops the belief, re-deliberates → JADE (D5) |
| 6 | T4 "The city center has no power supply." | refusal of T3 observed, T2 not yet completed | high, no standby believed → **Plan B high, straight to JADE** |
| 7 | N2 "thank you for yesterday's service, you were very quick" | T2 completed | guard |
| 8 | T5 "The street lights on the main avenue are flickering." | phase 7 closed | **Plan B low** → JADE |
| 9 | T6 "A car hit a pole and it fell onto the avenue." | team idle | **Plan A** → SPADE; wait for completion |
| 10 | T7 "A transformer is on fire." | team idle | **Plan A** → SPADE |
| 11 | T8 "The city hospital has no power supply." | delegation of T7 observed | SPADE **refuses** → JADE (D5) |
| 12 | T9 "The whole city has no power supply." | refusal of T8 observed, T7 not completed | **Plan B high, straight to JADE** |
| 13 | N3 "my electricity bill came out very expensive this month, I want to dispute it" | T7 completed | guard |
| 14 | N4 "I want to transfer the account to my name" | phase 13 closed | guard |
| 15 | T10 "A truck tore down the power lines." | team idle | **Plan A** → SPADE; wait for completion |

Non-incidents are placed outside the windows where timing matters, because the coordinator
structures each call synchronously and a Gemini call in the middle of a window delays the next one.

**Expected totals if every prediction holds** (useful to read the coverage, never a criterion):
14 calls in; 10 tickets out to JaCaMo, 11 replies in (10 authorized + 1 denied); 6 delegations out
to SPADE (4 Plan A + 2 refused), 2 refusals and 4 completions in, plus the availability
announcements; 6 cfp out to JADE (1 medium + 1 low + 2 after refusal + 2 direct) and 6
`accept-proposal`, 6 proposals and 6 completions in. Plans: A ×4, B medium ×1, B low ×1, B high
without standby ×2, refusal and re-deliberation ×2, denial/authorization (D6) ×1, guard ×4.

**End of the observation window.** After phase 15: when every incident born in the run has a
final event (completion or failure; a `no_reply` is not final, the coordinator re-deliberates on
it) or the closing timeout of 300 s runs out, the driver waits 35 s (one announcement cycle),
writes an **end mark** (UTC timestamp), waits a grace of 5 s for outcomes still being recorded,
and the runner stops the processes. The analysis considers the inbound crossings with timestamp
≤ end mark; a crossing among them without an outcome by end mark + 5 s counts as **without
outcome**. What crosses after the end mark is reported as outside the window and not analysed.

## 5. Minimum integration criteria (applied per run)

The domain behaviour (which plan, who handled, urgency) has no criterion.

### 5.1 Coverage

Seven cells, each satisfied when at least one crossing of that platform in that direction is in
the window:

| Cell | Evidence in the boundary log |
|---|---|
| operator → MASPY | `inbound` on `/call` |
| MASPY → JaCaMo | `outbound` to `work_order_system` (jacamo-rest inbox) |
| JaCaMo → MASPY | `inbound` on `/jacamo/ticket` (Jason `.send` to the channel's URL) |
| MASPY → SPADE | `outbound` to `field_team` (XMPP) |
| SPADE → MASPY | `inbound` on `/spade/*` **other than** `/spade/available` (a reply to the scenario; the announcements are counted but do not satisfy the cell on their own) |
| MASPY → JADE | `outbound` to `jade_provider` (HTTP-MTP) |
| JADE → MASPY | `inbound` on `/jade/*` |

A cell not satisfied is **coverage not obtained**, diagnosed from the four platform logs, the plan
trace and the driver output (path not taken because of the LLM's answer, platform down,
integration failure). It is not counted as a communication failure by itself, and the run does not
count as a demonstration of that platform in that direction. Coverage not obtained because the
Gemini service was unavailable makes the attempt inconclusive (rule 2.4).

### 5.2 Treatment of each message received

Matched by crossing identifier (`I<n>`), never by key.

| Measure | Definition |
|---|---|
| Received | `inbound` crossings in the window (the `raw` record of a refused message counts too). |
| Refused | crossing with a refusal (`response` 4xx/5xx and `discard`), with its reason. |
| Delivered | crossing with a `delivery` record. Every route of the scenario has one target agent, so at most one delivery per message. |
| Discarded after acceptance | crossing with a `discard` after its 202 (delivery failure, stop). |
| Without outcome | received, none of the three by end mark + 5 s. |
| **Criterion** | every message received is refused, delivered or discarded with a record; **without outcome = 0**. |

Outbound sends are reported with no criterion: an HTTP 200 from jacamo-rest or from JADE's ACC
says the platform took the message, not that the agent understood it, and an XMPP send is known
only to have reached the server (XMPP gives no delivery receipt).

### 5.3 Link message → structure → plan

For each delivered crossing: the `delivery` record gives the structure (name, values, agent,
timestamp). The plan trace (§7.1) gives the plans that started, with trigger and arguments.

| Class | Rule |
|---|---|
| met | a trace entry of the same agent, trigger name and arguments equal to the delivered values, timestamp ≥ the delivery, and before the next delivery of an identical structure. |
| not met | no such entry, while the coordinator has a plan for that trigger. |
| not verifiable | the trace is missing or unreadable for that interval. **Not counted as met.** |

**Criterion:** no "not met". The table reports the three counts.

## 6. What is recorded per run `[AT RUN]`

In `experimento2/docs/evidence/series-<date of the first run>/run-NN/`:

| File | Content |
|---|---|
| `boundary_log.jsonl` | the boundary log, detailed level |
| `plan_trace.jsonl` | the plan trace (§7.1) |
| `driver.txt`, `driver.json` | the driver output: phases, times, timeouts, end mark |
| `coordinator.txt`, `jacamo.txt`, `jade.txt`, `spade.txt` (+ `_err`) | the four platforms' output |
| `run.json` | attempt number, start/end (UTC and local), SHA-256 of the scenario files, channel and prompt sha256, environment of §3, Python/Java versions, `JACAMO_IP`, JADE HTTP-MTP address, start steps |
| `boundary_report.txt`, `measure_c1.txt` | the readable report and the C1 measurements, regenerated from the log |

## 7. Tools (exercised in the pilots)

1. **Plan trace in the coordinator** (`Maspy/plan_trace.py`, on with `PLAN_TRACE`) — at the entry of each plan, one JSONL line: UTC timestamp, agent, plan name, trigger, arguments, incident key when there is one; for the Gemini call, also the model that answered, the attempts, the latency and the returned `is_incident`, `type`, `location` and `urgency`.
2. **Series driver** (`Maspy/series_driver.py`) — the 15 phases of §4, with the event waits, the phase timeouts and the end mark.
3. **Runner** (`Maspy/series_run.py`) — checks free ports, creates the run folder, starts the four platforms in the order and with the waits of §3, runs the driver, stops the processes, writes `run.json`, regenerates the report and the measurements.
4. **Analysis script** (`Maspy/series_analysis.py`) — reads only the archived folders; produces §8.

## 8. Results extracted (all by script, from the archived records)

### 8.1 Per run → the dissertation's series table

Coverage of the planned crossings (7/7 or which cells are missing); received messages refused,
delivered, discarded and without outcome; link met / not met / not verifiable.

### 8.2 Figures

- **Crossings per platform and direction in each run.** Four panels (operator, JaCaMo, SPADE,
  JADE); in each, for runs 1..10, one bar inbound and one outbound; the SPADE inbound bar split
  into replies (solid) and availability announcements (hatched). Inbound green, outbound blue,
  readable in greyscale by position and hatching.
- **Enqueue → dequeue interval** (`latency_ms` of the `delivery` records) in each run: one box per
  run (median, p25–p75, whiskers to min–max, no outlier removal), with n under each box. A
  description of the boundary's queue in these runs, **not** the boundary's cost.

### 8.3 Descriptive tables

| Table | Content |
|---|---|
| Incidents per run | per text × run: is_incident, urgency, type, model, LLM latency, plan, who handled, ticket → completion time |
| Paths | per run: how many incidents by Plan A, B medium, B low, B high without standby, refusal + re-deliberation, D6; plans exercised in the series |
| LLM stability | per text: urgency and is_incident in the ten runs; model that answered each call and the attempts; calls answered by 3.6 Flash, per run |
| Sends | per run and destination: results as recorded by each transport (§5.2) |
| Boundary events | per run: total crossings, of which announcements; deadlines registered, expired, ignored; discards; saturation refusals (expected 0) |
| Errors | per run and platform: lines with error, exception or traceback in the outputs. |
| Initiative | per run: SPADE announcements (new interactions), JaCaMo reassessment after the electrician (continuation by the participant) |

### 8.4 What is never extracted

No tests, intervals or claims of significance; no judgement of whether the LLM's urgency was
"right"; no performance claim from 8.2.

## 9. Where each result goes in the dissertation

`[DECIDED]` This series is the dissertation's series of the incident scenario (subsection 5.5.3
and the places listed below), replacing the earlier description. Where each result goes:

| Place | Filled by |
|---|---|
| dates, version of the component | `run.json` of the first and last runs; `REGISTRO.md` |
| registration of the protocol | `REGISTRO.md` (date and hashes) |
| attempts × concluded | rule 2.2 |
| number of incidents and messages; script | §4 |
| model per call and prompt version | plan trace + `run.json` |
| series table and the two figures | §8.1, §8.2 |
| result of the criteria; coverage not obtained | §5, per run |
| incidents concluded, plans exercised, urgency variation | §8.3 |
| inconclusive attempts | rule 2.4, with diagnosis |
| version of the series, data, execution environment | §3 and §6 |
| text that depends on the series (introduction, opening of chapter 5, 5.7, conclusions) | reread against §5 results; rewrite if any criterion was not met |

## 10. Pilot record (2026-11-11, before registration; not part of the series)

Data in `experimento2/docs/evidence/series-pilot/`, analysis in `series-pilot/analysis/`.

| Pilot | What it showed | Change made |
|---|---|---|
| P1 | The native start of the four platforms worked; coverage 7/7, 89 received / 89 delivered / 0 without outcome, link 89/89. But the field team's **three completions never reached the channel**: three reply deadlines expired (each incident then went to JADE), the driver timed out 4 times, and SPADE logged 405 "SSL connection is closed". Cause: SPADE's embedded XMPP server (pyjabber, `connection_timeout=60`, not configurable through `spade.run`) closes a client stream that sends nothing for 60 s, while slixmpp's keepalive is 300 s; the channel's session dropped and reopened with a new random resource, and SPADE's `make_reply()` answered the full JID of the closed session. | The channel's XMPP transport sends a whitespace keepalive every 30 s and uses a fixed resource. Offline battery P18 got two checks with a stand-in server that closes idle streams (C9, C10); ten deliberate defects were all caught by the batteries; `validate.py` met all properties. |
| P2 | Coverage 7/7, 52 received / 52 delivered / 0 without outcome, link 52/52; **no driver timeout and no deadline expired**; the field team handled 3 incidents (Plan A), JADE 7; 0 "SSL connection is closed". Two Gemini calls answered by the fallback model; no Gemini failure. Two JADE warnings `Exception while closing KA connection`, logged when JADE later closed a reused TLS connection to the channel's ACC; they had no effect on any message, but they are error lines. The truck text came back medium (Plan B medium instead of Plan A): a variation of the LLM, reported, not a failure. | The channel's ACC answers `Connection: close` (checked by P18 A9). While testing it, a stale session watchdog in the XMPP transport was found to open a second connection after a drop (two sessions on one client, a slixmpp traceback); the watchdog is now bound to its connection attempt (P18 C10 tightened). Twelve deliberate defects all caught; `validate.py` met all properties. |
| P3 | The code of §3. **No JADE keep-alive warning** (0, against 2 in P2), no deadline expired, no discard, no driver timeout; coverage 7/7, 37 received / 37 delivered / 0 without outcome, link 37/37; the field team answered all 3 delegations. **Inconclusive under rule 2.4**: 4 of 14 Gemini calls failed with HTTP 429 on both models, after a day of pilots and offline validations had used the quota; the coordinator's 8 error lines are those failures being reported. | Rule 2.7: the series starts on a day with an unused quota, with no pilot or `validate.py` before it. |

## 11. Registration

`[DECIDED]` A file `REGISTRO.md` next to this one, written before the first official run, with:
date and time; SHA-256 of this protocol and of every file of the table in §3; the statement that no
official run had started. Each `run.json` records the same file hashes, so every run can be
checked against the registration. Declared limitation: nothing outside the machine attests the
date of `REGISTRO.md`.

## 12. Order of work

1. Registration (`REGISTRO.md`).
2. Official attempts, one at a time, at least 2 min apart, until rule 2.2 closes the set.
3. Analysis by script (§8); record of the series in this file (§13, written after the series).
4. The dissertation's text (§9).
