# Registration of the series protocol

**Registered on 2026-11-11 13:55:43 -0300** (local time of the machine; UTC 2026-11-11 16:55:43).

This file registers `docs/series-protocol.md` (protocol §11). From now on, a run of the series is a
run of this protocol only if the scenario hashes recorded in its `run.json` are the ones below.
Any later change to these files is a new revision of the protocol, declared next to the results.

**No official run had started at the time of registration.** The only runs made so far are the
three pilots in `docs/evidence/series-pilot/` (P1, P2, P3), which are not part of the series.
Official series folders under `docs/evidence/` at registration: none.

Declared limitation (protocol §11): nothing outside this machine attests the date of this file.

## SHA-256 of the registered files

| File | SHA-256 |
|---|---|
| `docs/series-protocol.md` | `2a97788c8b0ac6eb0c7c16466b1c08e5ce6be43ecf39e66ee699d77efb457f7a` |
| `docs/replacement-criterion.md` | `c6b40a77f3257b16c7a4ddf8dfa4abdd0e297041852ced853287bbef82959974` |
| `Maspy/external_channel.py` | `81f6cee5a4d8b66d71bdc8c23042182f1f79d09efec937a07834dbbd4eac5c1a` |
| `Maspy/incident_coordinator.py` | `6e964428be6625fc59fbbea9afe7502c7b0de44366750d7ac2bcfd184c65bfa5` |
| `Maspy/xmpp_transport.py` | `352ee4f6a6f9d04c96cc22be2866378548f5997d549d649634daa5077b39b8b1` |
| `Maspy/fipa_mtp_transport.py` | `d8911ad55d0c2d6476a018dc32b5a5efa4ae31bdfc81237a1aa36faa85ab4842` |
| `Maspy/gemini_adapter.py` | `1ed6bf0d740d733218eeb6634ef129ef756a226cdf09151dc3910f7a9a1654b9` |
| `Maspy/staff_roster.py` | `10360ca12ad85bbd9d107a6acc3d826b7da0968a88df217c2ff399c03d3ce0ba` |
| `Spade/field_team.py` | `87e5aa0e045e21464b642d04f77fe622829454297600c4387ee018cb372aae09` |
| `Jade/src/power_grid/IncidentProvider.java` | `c81dbfb1f0c8a77692cc44d4113143687953caf6d7a0aed03fa0b541276c2730` |
| `JacamoWeb/examples/incidents/incident.jcm` | `65b6b65fcb4c19b452f6da7b73b2359a485c13d362ed12819da8248b6ddcbcce` |
| `JacamoWeb/examples/incidents/work_order.asl` | `39b6b33bffa04f9a57e58d6634d8b24d75912ee0901f4aaa4cd79c4c09a0cb27` |
| `Maspy/series_run.py` | `1f3073d586a6714d9503a6ca572aad3f15d78777cdd18ee7e1d6100d2e436188` |
| `Maspy/series_driver.py` | `ef59f0b1392ce9b25ee3646a727d353058c10edca3bc7b1afea9f243d91514c0` |
| `Maspy/series_analysis.py` | `ea1d87a0f882593ce5729f5996c9b92fcfe0f1656ff609e0f7f106e1d842d2b5` |
| `Maspy/plan_trace.py` | `41a6a9ff1c93911cbf38ec8ec2fb401a0578848298c1071dbc5ac36d916df3b1` |

The ten scenario files are the ones the runner hashes into each `run.json` (`scenario_sha256`);
the protocol, the replacement criterion and the four tools are registered here as well.
