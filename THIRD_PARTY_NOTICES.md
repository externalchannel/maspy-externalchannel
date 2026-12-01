# Third-party material

The MIT license in [`LICENSE`](LICENSE) covers the files written for this project. The
material below is included because the four-platform demonstration (C1) needs it to run, and it
keeps its own terms.

## `incidents/JacamoWeb/` — jacamo-web

A copy of [jacamo-web](https://github.com/jacamo-lang/jacamo-web), the web interface and REST
API (jacamo-rest) of JaCaMo, by the JaCaMo developers. It is the platform the work order system
runs on.

- **License.** The upstream repository is public, has no license file (checked on 2026-12-01)
  and has been archived, read-only, since 2025-07-08. Its `package.json` declares
  `"license": "ISC"` (author Cleber Jorge Amaral); the copy is redistributed here on that basis.
  JaCaMo itself is distributed under the LGPL; that does not by itself cover this repository.
- The front-end libraries bundled under `src/resources/js/` (Ace, d3-graphviz and others) keep
  their own licenses, stated in their files. The Gradle wrapper (`gradlew`, `gradlew.bat` and
  `gradle/wrapper/gradle-wrapper.jar`) is Gradle's (Apache 2.0). The jar is versioned with
  `git add -f`: jacamo-web's own `.gitignore` excludes every `*.jar`, and without it JaCaMo does
  not start from a fresh clone.
- **One upstream file had its comments translated by mistake** during the translation of this
  project to English, and was restored to the original:
  `src/main/java/jacamo/web/implementation/WebImplOrg.java`. No other upstream file is modified.

**Files in that folder written for this project** (covered by the MIT license):

| file | what it is |
|---|---|
| `examples/incidents/incident.jcm` | C1: the work order system's JaCaMo application |
| `examples/incidents/work_order.asl` | C1: the work order agent (authorization from the Moise organization) |
| `examples/incidents/orchestrator.asl` | Phase 2: creates the organization and walks its goals, for the `curl` checks |
| `examples/incidents/phase2_organization.jcm` | Phase 2: the application that runs the orchestrator |
| `src/org/power_grid.xml` | C1: the Moise organization of the domain |
| `examples/logistics/freight_manager.jcm` | WESAAC PoC scenario, kept as the baseline |
| `examples/logistics/negotiator.asl` | WESAAC PoC scenario |
| `examples/logistics/zip_lookup.asl` | WESAAC PoC scenario |
| `src/main/java/BrasilApiCepClient.java` | WESAAC PoC: CArtAgO artifact for the postal-code API |
| `src/main/java/spade/send_msg.java` | WESAAC PoC: internal action Jason → HTTP |

## `incidents/Jade/lib/jade-4.3.jar` — JADE

[JADE](https://jade.tilab.com/) 4.3, by Telecom Italia, distributed under the **GNU Lesser
General Public License v2.1**. It is included unmodified. The agent in `incidents/Jade/src/`
(`IncidentProvider`) was written for this project and uses the standard `ContractNetResponder`
class without changes.

## Not included

The Python dependencies (`maspy-ml`, `aiohttp`, `spade`, `requests`) are installed with `pip`
from `requirements.txt` and are not part of this repository.
