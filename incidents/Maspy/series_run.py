# -*- coding: utf-8 -*-
"""
series_run.py
=============
Runs ONE attempt of the series of ten full runs (docs/series-protocol.md): starts the four
platforms in fresh processes, drives the script (series_driver.py), stops everything and
archives the records of the attempt in one folder.

    python series_run.py --out ../docs/evidence/series-<date>/run-01 --attempt 1
    python series_run.py --out ../docs/evidence/series-pilot/pilot-1 --attempt P1 --pilot

It does what `start_demo.bat` does, without windows, pauses or typing, and with the fixed
conditions of section 3 of the protocol set HERE, in one place:

  - SPADE_EXECUTION_TIME_S=120, FIELD_TEAM_DEADLINE_S=240;
  - Gemini: gemini-3.5-flash-lite only, up to 6 attempts (protocol revision 2);
  - boundary log at the detailed level, plan trace on;
  - JACAMO_IP detected ONCE and pinned for every process (jacamo-rest publishes on the
    machine's network address, not on localhost);
  - the Java NIO workaround of scripts/java_nio_fix.bat, for JaCaMo.

Run folder: boundary_log.jsonl, plan_trace.jsonl, driver.txt, driver.json, the four
platforms' outputs (stdout and stderr), run.json (conditions and versions),
boundary_report.txt and measure_c1.txt.

maspy-externalchannel-nativo (2026-11-11): the platforms start NATIVELY -- JADE with its own
HTTP-MTP (mutual TLS, official parameters, no JadeBridge), SPADE with its own XMPP (embedded
server, no HTTP endpoint), JaCaMo with JCMRest -- the same commands live_full.py uses. The
folder has no git: the run records the SHA-256 of the scenario files instead of a commit.

It does not classify the attempt (concluded / inconclusive): that is the analysis, from the
archived records (series_analysis.py), so that the rule is applied the same way to every run.
"""
import argparse
import hashlib
import json
import os
import platform
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                       # experimento2
REPO = os.path.dirname(ROOT)                       # maspy-externalchannel-nativo

FIXED_ENV = {
    "SPADE_EXECUTION_TIME_S": "120",
    "FIELD_TEAM_DEADLINE_S": "240",
    # Gemini 3.5 Flash-Lite ONLY, no other model (protocol revision 2, author's decision
    # 2026-11-12). The series of 2026-11-12 (revision 1) fell back to 3.6 Flash whenever
    # Flash-Lite failed, and 3.6 Flash allows only 20 requests a day on the free tier: it ran
    # out at attempt 9, and from then on a Flash-Lite failure had nowhere to go. Flash-Lite
    # allows 500 a day and 15 a minute: a failing call is retried on it instead.
    "GEMINI_MODEL": "gemini-3.5-flash-lite",
    "GEMINI_FALLBACK_MODELS": "gemini-3.5-flash-lite",
    # Up to 6 attempts on Flash-Lite for a 503 or a timeout, the wait doubling (3 + 6 + 12 +
    # 24 + 48 s = 93 s). Pilots P4 and P5 each had calls answered only at the 4th attempt
    # (author's decision 2026-11-12: from 4 to 5); in P7 a call got five 503 in 71 s and
    # failed (author's decision the same day: from 5 to 6).
    "GEMINI_ATTEMPTS": "6",
    "GEMINI_RETRY_WAIT_S": "3",
    "BOUNDARY_LOG_LEVEL": "detailed",
    "PYTHONIOENCODING": "utf-8",
}
PORTS = {8080: "jacamo-rest", 1099: "JADE platform", 7778: "JADE HTTP-MTP ACC",
         9200: "MASPY coordinator", 9201: "coordinator HTTP-MTP ACC",
         5222: "SPADE embedded XMPP server"}
# The JDK's java.exe: the `java` on PATH on this machine is a launcher stub, and stopping it
# left JADE running.
JAVA = os.path.join(os.environ.get("JAVA_HOME", r"C:\Program Files\Java\jdk-17"), "bin",
                    "java.exe")
# Files whose content defines the scenario; their SHA-256 goes into run.json (no git here).
SCENARIO_FILES = ["Maspy/external_channel.py", "Maspy/incident_coordinator.py",
                  "Maspy/xmpp_transport.py", "Maspy/fipa_mtp_transport.py",
                  "Maspy/gemini_adapter.py", "Maspy/staff_roster.py", "Spade/field_team.py",
                  "Jade/src/power_grid/IncidentProvider.java",
                  "JacamoWeb/examples/incidents/incident.jcm",
                  "JacamoWeb/examples/incidents/work_order.asl"]
JACAMO_UP_S = 480
JACAMO_SETTLE_S = 20      # the Jason agent sets up the organization after the REST API is up


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def detect_ip() -> str:
    # The SAME choice jacamo-rest makes for itself (InetAddress.getLocalHost()), as the
    # coordinator and the roster do (interoperability gap I6). The qualification asked the
    # route to 8.8.8.8, which can pick another interface than the one jacamo-rest publishes.
    try:
        return socket.gethostbyname(socket.gethostname())
    except OSError:
        return "127.0.0.1"


def jade_tls_flags() -> list:
    """JADE's official HTTPS parameters for mutual TLS (security/setup_mtp_tls.py), unless
    JADE_MTP_SECURE=0 -- the same switch the coordinator reads."""
    if os.environ.get("JADE_MTP_SECURE", "1") != "1":
        return []
    sys.path.insert(0, os.path.join(ROOT, "security"))
    import setup_mtp_tls
    return setup_mtp_tls.main()["jade_flags"]


def file_text(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def listening(host: str, port: int) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(1)
    try:
        return s.connect_ex((host, port)) == 0
    finally:
        s.close()


def wait_port(host: str, port: int, timeout: float, what: str) -> bool:
    limit = time.time() + timeout
    while time.time() < limit:
        if listening(host, port):
            print(f"  {what} listening on {port}", flush=True)
            return True
        time.sleep(2)
    print(f"  {what} did NOT come up on {port} in {int(timeout)} s", flush=True)
    return False


def sha256_file(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def prompt_sha256() -> str:
    sys.path.insert(0, HERE)
    import gemini_adapter as G
    blob = G.SYSTEM_PROMPT + json.dumps(G.INCIDENT_SCHEMA, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


# Python distributions whose behaviour the run depends on (DevSecOps review O2, 2026-11-12).
PACKAGES = ("maspy-ml", "aiohttp", "spade", "pyjabber", "slixmpp_multiplatform", "requests",
            "urllib3", "cryptography", "jinja2")


def components() -> dict:
    """Versions of the Python packages and SHA-256 of the Java libraries that actually ran.

    JaCaMo (0.10-SNAPSHOT) and Jason (2.6-SNAPSHOT) come from Gradle's cache under versions
    that can change with the same name: the hash of each jar is what tells two runs apart.
    Paths are kept relative to the cache, so the record carries no user folder.
    """
    from importlib import metadata
    packages = {}
    for name in PACKAGES:
        try:
            packages[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            packages[name] = None
    jars = {"Jade/lib/jade-4.3.jar": sha256_file(os.path.join(ROOT, "Jade", "lib", "jade-4.3.jar"))}
    cache = os.path.join(os.path.expanduser("~"), ".gradle", "caches", "modules-2", "files-2.1")
    for group in (os.path.join(cache, "org.jacamo"), os.path.join(cache, "org.jason")):
        for folder, _, files in os.walk(group):
            for f in files:
                if f.endswith(".jar"):
                    path = os.path.join(folder, f)
                    jars[os.path.relpath(path, cache).replace(os.sep, "/")] = sha256_file(path)
    return {"python_packages": packages, "jars": dict(sorted(jars.items()))}


def git(*args) -> str:
    try:
        return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True,
                              timeout=20).stdout.strip()
    except Exception as exc:
        return f"error: {exc}"


def version(cmd) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        return (r.stdout + r.stderr).strip().splitlines()[0]
    except Exception as exc:
        return f"error: {exc}"


def start(name, cmd, cwd, env, out):
    so = open(os.path.join(out, f"{name}.txt"), "w", encoding="utf-8", errors="replace")
    se = open(os.path.join(out, f"{name}_err.txt"), "w", encoding="utf-8", errors="replace")
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=so, stderr=se, creationflags=flags)
    print(f"  started {name} (pid {p.pid})", flush=True)
    return p, so, se


def stop(name, proc) -> None:
    if proc.poll() is not None:
        print(f"  {name} had already exited (code {proc.returncode})", flush=True)
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                       capture_output=True, text=True)
    else:
        proc.kill()
    try:
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        pass
    print(f"  stopped {name}", flush=True)


def first_announcement(log_path: str) -> bool:
    if not os.path.isfile(log_path):
        return False
    with open(log_path, encoding="utf-8") as fh:
        for line in fh:
            if '"direction": "delivery"' in line and '"provider_available"' in line:
                return True
    return False


def main() -> int:
    ap = argparse.ArgumentParser(description="One attempt of the series of ten runs.")
    ap.add_argument("--out", required=True, help="folder of this attempt (must not exist)")
    ap.add_argument("--attempt", required=True, help="attempt number, or P1/P2 for pilots")
    ap.add_argument("--pilot", action="store_true", help="pilot run, not part of the series")
    args = ap.parse_args()

    out = os.path.abspath(args.out)
    if os.path.exists(out):
        print(f"ERROR: {out} already exists; every attempt gets a folder of its own.")
        return 2

    jacamo_ip = os.environ.get("JACAMO_IP") or detect_ip()
    busy = [f"{p} ({n})" for p, n in PORTS.items()
            if listening(jacamo_ip if p == 8080 else "127.0.0.1", p)]
    if busy:
        print("ERROR: something is already listening on: " + ", ".join(busy))
        print("A process from an earlier run was left over. Stop it and run this again.")
        return 2
    os.makedirs(out)

    log_path = os.path.join(out, "boundary_log.jsonl")
    trace_path = os.path.join(out, "plan_trace.jsonl")
    env = dict(os.environ)
    # Set by some shells (Git Bash, the Claude app): it stops cmd from finding a program in
    # the current folder, and `gradlew.bat` is found that way. The .bat launchers run
    # without it, and so do the platforms here.
    env.pop("NoDefaultCurrentDirectoryInExePath", None)
    env.update(FIXED_ENV)
    env.update({"JACAMO_IP": jacamo_ip, "BOUNDARY_LOG": log_path, "PLAN_TRACE": trace_path,
                "LOGS": out})
    java_env = dict(env)
    if not java_env.get("JAVA_TOOL_OPTIONS"):
        uds = os.path.join(os.environ.get("SystemDrive", "C:") + os.sep, "tmp", "uds")
        os.makedirs(uds, exist_ok=True)
        java_env["JAVA_TOOL_OPTIONS"] = f"-Djdk.net.unixdomain.tmpdir={uds}"

    run = {
        "attempt": args.attempt,
        "pilot": args.pilot,
        "protocol": "experimento2/docs/series-protocol.md",
        "started_utc": now_iso(),
        "started_local": datetime.now().isoformat(timespec="seconds"),
        "version_control": "none (folder without git, author's choice); see scenario_sha256",
        "scenario_sha256": {f: sha256_file(os.path.join(ROOT, f)) for f in SCENARIO_FILES},
        "channel_sha256": sha256_file(os.path.join(HERE, "external_channel.py")),
        "prompt_sha256": prompt_sha256(),
        "fixed_env": FIXED_ENV,
        "jacamo_ip": jacamo_ip,
        "java_tool_options": java_env.get("JAVA_TOOL_OPTIONS"),
        "python": sys.version.split()[0],
        "java": version([JAVA, "-version"]),
        "os": platform.platform(),
        "machine": platform.processor(),
        "components": components(),
    }
    print("=" * 78)
    print(f"  SERIES RUN - attempt {args.attempt}{' (PILOT)' if args.pilot else ''}")
    print(f"  folder : {out}")
    print(f"  code   : channel sha256 {run['channel_sha256'][:8]} "
          f"(no git; scenario hashes in run.json)")
    print("=" * 78, flush=True)

    procs = []
    steps = {}
    driver_code = None
    try:
        print("\n[1/5] JaCaMo", flush=True)
        procs.append(("jacamo", *start(
            "jacamo", ["cmd", "/c", r".\gradlew.bat", "run",
                       "--args=examples/incidents/incident.jcm"],
            os.path.join(ROOT, "JacamoWeb"), java_env, out)))
        steps["jacamo_up"] = wait_port(jacamo_ip, 8080, JACAMO_UP_S, "jacamo-rest")
        time.sleep(JACAMO_SETTLE_S)

        print("\n[2/5] JADE", flush=True)
        tls = jade_tls_flags()
        scheme = "https" if tls else "http"
        procs.append(("jade", *start(
            "jade", [JAVA, "--add-opens",
                     "java.xml/com.sun.org.apache.xerces.internal.jaxp=ALL-UNNAMED",
                     # -conf FIRST: JADE's -conf discards the options placed before it on the command line (-name, -local-host and acceptlocalhostonly were lost that way, 2026-11-12).
                     "-cp", "bin;lib/jade-4.3.jar", "jade.Boot", *tls, "-name", "jade",
                     "-local-host", "127.0.0.1", "-local-port", "1099",
                     "-jade_imtp_leap_JICP_JICPServer_acceptlocalhostonly", "true",
                     "-mtp", f"jade.mtp.http.MessageTransportProtocol({scheme}://127.0.0.1:7778/acc)",
                     "provider:power_grid.IncidentProvider"],
            os.path.join(ROOT, "Jade"), java_env, out)))
        run["jade_mtp"] = f"{scheme}://127.0.0.1:7778/acc"
        limit = time.time() + 60
        while time.time() < limit and "waiting for a CFP" not in file_text(
                os.path.join(out, "jade.txt")):
            time.sleep(1)
        steps["jade_up"] = "waiting for a CFP" in file_text(os.path.join(out, "jade.txt"))
        print(f"  JADE provider ready (HTTP-MTP {scheme}): {steps['jade_up']}", flush=True)

        print("\n[3/5] MASPY coordinator", flush=True)
        procs.append(("coordinator", *start(
            "coordinator", [sys.executable, "-u", "incident_coordinator.py"], HERE, env, out)))
        steps["coordinator_up"] = wait_port("127.0.0.1", 9200, 60, "coordinator")

        print("\n[4/5] SPADE field team", flush=True)
        procs.append(("spade", *start(
            "spade", [sys.executable, "-u", "field_team.py"], os.path.join(ROOT, "Spade"),
            env, out)))
        # No port of its own any more: the team is up when its first availability
        # announcement has crossed the boundary over XMPP.
        limit = time.time() + 120
        while time.time() < limit and not first_announcement(log_path):
            time.sleep(1)
        steps["first_announcement"] = first_announcement(log_path)
        steps["spade_up"] = steps["first_announcement"]
        print(f"  first availability announcement delivered over XMPP: "
              f"{steps['first_announcement']}", flush=True)

        print("\n[5/5] driver", flush=True)
        run["driver_started_utc"] = now_iso()
        with open(os.path.join(out, "driver.txt"), "w", encoding="utf-8") as fh:
            p = subprocess.Popen(
                [sys.executable, "-u", "series_driver.py", "--log", log_path, "--trace",
                 trace_path, "--summary", os.path.join(out, "driver.json")],
                cwd=HERE, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace")
            for line in p.stdout:
                print(line, end="", flush=True)
                fh.write(line)
            driver_code = p.wait()
    except KeyboardInterrupt:
        print("\nINTERRUPTED by the operator.", flush=True)
        run["interrupted"] = True
    finally:
        print("\nStopping the platforms", flush=True)
        for name, proc, so, se in reversed(procs):
            stop(name, proc)
            so.close()
            se.close()

    run["steps"] = steps
    run["driver_exit_code"] = driver_code
    run["ended_utc"] = now_iso()
    try:
        with open(os.path.join(out, "driver.json"), encoding="utf-8") as fh:
            run["end_mark"] = json.load(fh).get("end_mark")
    except (OSError, ValueError):
        run["end_mark"] = None
    with open(os.path.join(out, "run.json"), "w", encoding="utf-8") as fh:
        json.dump(run, fh, ensure_ascii=False, indent=2)

    # The readable report and the C1 measurements, regenerated from the archived log.
    subprocess.run([sys.executable, "boundary_report.py", log_path, "-o",
                    os.path.join(out, "boundary_report.txt")], cwd=HERE, env=env,
                   capture_output=True)
    with open(os.path.join(out, "measure_c1.txt"), "w", encoding="utf-8") as fh:
        subprocess.run([sys.executable, "measure_c1.py", log_path], cwd=HERE, env=env,
                       stdout=fh, stderr=subprocess.STDOUT)
    print(f"\nDone. Records in {out}")
    print(f"End mark: {run['end_mark']}")
    return 0 if driver_code == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
