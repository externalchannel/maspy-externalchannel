# Orchestrates the official series (docs/series-protocol.md, rule 2.2): one attempt at a time,
# 2 min apart, until 10 concluded or 15 attempts. Before the first attempt, and after each one,
# the registered files are checked against docs/REGISTRO.md; any difference stops the series.
# Stops on anything that needs a human reading. Usage: python run_series.py <progress log>
#   optional: --first N   (continue the numbering after an interrupted session)
import hashlib
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))                 # docs/evidence/series-<date>
EXP2 = os.path.abspath(os.path.join(HERE, "..", "..", ".."))     # experimento2
MASPY = os.path.join(EXP2, "Maspy")
REGISTRO = os.path.join(EXP2, "docs", "REGISTRO.md")
LOG = sys.argv[1]
FIRST = int(sys.argv[sys.argv.index("--first") + 1]) if "--first" in sys.argv else 1
sys.path.insert(0, MASPY)
import series_analysis as A  # noqa: E402


def say(msg):
    print(msg, flush=True)
    with open(LOG, "a", encoding="utf-8") as fh:
        fh.write(msg + "\n")


def registered() -> dict:
    rows = re.findall(r"^\| `([^`]+)` \| `([0-9a-f]{64})` \|$",
                      open(REGISTRO, encoding="utf-8").read(), re.M)
    return dict(rows)


def mismatches() -> list:
    bad = []
    for rel, digest in registered().items():
        with open(os.path.join(EXP2, rel), "rb") as fh:
            if hashlib.sha256(fh.read()).hexdigest() != digest:
                bad.append(rel)
    return bad


bad = mismatches()
if bad:
    say(f"=== STOP before the first attempt: files differ from REGISTRO.md: {bad}")
    sys.exit(2)
say(f"=== registered files checked: {len(registered())} OK ({time.strftime('%Y-%m-%d %H:%M:%S')})")

# Attempts already in this folder (a session resumed after an interruption) count as they were
# classified; the numbering continues from --first.
concluded = 0
for d in sorted(os.listdir(HERE)):
    if d.startswith("run-") and os.path.isfile(os.path.join(HERE, d, "run.json")):
        try:
            if A.analyse_run(os.path.join(HERE, d))["classification"] == "concluded":
                concluded += 1
        except Exception:
            pass
if concluded:
    say(f"=== resuming: {concluded} concluded attempt(s) already in the folder")

for n in range(FIRST, 16):
    if concluded >= 10:
        break
    out = os.path.join(HERE, f"run-{n:02d}")
    say(f"=== ATTEMPT {n} start {time.strftime('%H:%M:%S')} (concluded so far: {concluded})")
    with open(LOG, "a", encoding="utf-8") as fh:
        code = subprocess.run([sys.executable, "-u", "series_run.py", "--out", out,
                               "--attempt", str(n)], cwd=MASPY, stdout=fh,
                              stderr=subprocess.STDOUT).returncode
    try:
        R = A.analyse_run(out)
    except Exception as exc:
        say(f"=== ATTEMPT {n} STOP: analysis failed ({type(exc).__name__}: {exc}); runner exit {code}")
        break
    run = json.load(open(os.path.join(out, "run.json"), encoding="utf-8"))
    steps = run.get("steps", {})
    reg = registered()
    run_hashes_ok = all(reg.get(f) == h for f, h in run.get("scenario_sha256", {}).items())
    t, l = R["treatment"], R["link"]
    say(f"=== ATTEMPT {n} result {time.strftime('%H:%M:%S')}: {R['classification']} | criteria met "
        f"{R['criteria_met']} | coverage {R['coverage_ok']}/7 | received {t['received']} "
        f"without outcome {t['without_outcome']} | link met {l['met']} not met {l['not_met']} "
        f"| Gemini failures {R['llm_failures']} other-model {R['model_switches']} | "
        f"plans {len(R['plans_exercised'])} | JACAMO_IP {run.get('jacamo_ip')} | "
        f"hashes as registered {run_hashes_ok} | runner exit {code}")
    bad = mismatches()
    if bad or not run_hashes_ok:
        say(f"=== ATTEMPT {n} STOP: registered files changed {bad} / run hashes ok {run_hashes_ok}")
        break
    if not all(steps.values()) or code != 0 or R["classification"] == "to review":
        say(f"=== ATTEMPT {n} STOP for reading: steps {steps}, runner exit {code}, "
            f"classification {R['classification']}")
        break
    if R["classification"] == "concluded":
        concluded += 1
    if concluded < 10 and n < 15:
        time.sleep(120)
say(f"=== SERIES SESSION FINISHED {time.strftime('%H:%M:%S')}: {concluded} concluded")
