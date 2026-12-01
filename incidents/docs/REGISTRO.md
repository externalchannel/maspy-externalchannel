# Registration of the series protocol, revision 2

**Registered on 2026-11-13 21:56:44 -0300** (local time of the machine; UTC 2026-11-14 00:56:44).

This file registers revision 2 of `docs/series-protocol.md` (protocol §11). From now on, a run of
the series is a run of this revision only if the scenario hashes recorded in its `run.json` are the
ones below. Any later change to these files is a new revision of the protocol, declared next to the
results.

**No run of revision 2 had started at the time of registration.** Official series folders under
`docs/evidence/` at registration: `series-20261112`, `series-20261113`. `series-20261112` is
the series of **revision 1** (8 concluded in 15 attempts; protocol §13), which stays in the record;
`series-20261113` exists and is empty, for the series of this revision. The pilots of this revision
(P4 to P10) are in `docs/evidence/series-pilot/` and are not part of the series. On the day of
registration, before it, the offline batteries ran without P7, so with no call to Gemini (rule 2.7;
`runs/validate_no_p7_20261113.txt`: PROTOCOL MET, 16 properties).

Revision 1 and its registration are kept unchanged in `docs/historico/` (`REGISTRO-rev1.md`,
`series-protocol-nativo-rev1.md` and the revision 1 versions of the files this revision changes,
`*-rev1.py`).

Declared limitation (protocol §11): nothing outside this machine attests the date of this file.

## SHA-256 of the registered files

| File | SHA-256 |
|---|---|
| `docs/series-protocol.md` | `cdd47c52bd438a864609423497a36fd36ac23fee51b9ed034e6106d03290eeb4` |
| `docs/replacement-criterion.md` | `c6b40a77f3257b16c7a4ddf8dfa4abdd0e297041852ced853287bbef82959974` |
| `Maspy/external_channel.py` | `81f6cee5a4d8b66d71bdc8c23042182f1f79d09efec937a07834dbbd4eac5c1a` |
| `Maspy/incident_coordinator.py` | `6e964428be6625fc59fbbea9afe7502c7b0de44366750d7ac2bcfd184c65bfa5` |
| `Maspy/xmpp_transport.py` | `352ee4f6a6f9d04c96cc22be2866378548f5997d549d649634daa5077b39b8b1` |
| `Maspy/fipa_mtp_transport.py` | `180781e0c72e845d1df5b0abb0682685c89221dcfb4a508a72931420bfa0685f` |
| `Maspy/gemini_adapter.py` | `be093bdc6e6a0df5df686bc3a3cf0273e0602ac84388688f2cc429dceb6966aa` |
| `Maspy/staff_roster.py` | `10360ca12ad85bbd9d107a6acc3d826b7da0968a88df217c2ff399c03d3ce0ba` |
| `Spade/field_team.py` | `87e5aa0e045e21464b642d04f77fe622829454297600c4387ee018cb372aae09` |
| `Jade/src/power_grid/IncidentProvider.java` | `c81dbfb1f0c8a77692cc44d4113143687953caf6d7a0aed03fa0b541276c2730` |
| `JacamoWeb/examples/incidents/incident.jcm` | `65b6b65fcb4c19b452f6da7b73b2359a485c13d362ed12819da8248b6ddcbcce` |
| `JacamoWeb/examples/incidents/work_order.asl` | `39b6b33bffa04f9a57e58d6634d8b24d75912ee0901f4aaa4cd79c4c09a0cb27` |
| `Maspy/series_run.py` | `d150a2447402bce6b0195e0759e1dce12e32d5c008cafa7f20900cb785f6458b` |
| `Maspy/series_driver.py` | `0c976ab7fb83d9b2390630d3eb669fa9a238ad9ed4c5bbd0f7a1856e2461cdd2` |
| `Maspy/series_analysis.py` | `ea1d87a0f882593ce5729f5996c9b92fcfe0f1656ff609e0f7f106e1d842d2b5` |
| `Maspy/plan_trace.py` | `6b793820e8b9e8c7ebef378332f790e2de8feffa4632c1d7c12131b55c7e48d2` |
| `security/setup_mtp_tls.py` | `1284b1c426c042c4cfdcd6dea594403bea11fe3d0d200508e1b318da700438e6` |
| `requirements.txt` | `9a85ba4a7184440ec789330a549d39608f9cefba7fde5d464ac43d7981cc994f` |

The ten scenario files are the ones the runner hashes into each `run.json` (`scenario_sha256`);
the protocol, the replacement criterion, the four tools, the TLS setup the runner calls on every run
and the pinned requirements are registered here as well.
