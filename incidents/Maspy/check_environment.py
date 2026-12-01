# -*- coding: utf-8 -*-
"""Checks what can be demonstrated in this environment.

Looks at what each demonstration needs (Python packages, Java, ports, the Gemini key, the
neighbouring intersection folder) and reports which ones are ready. It changes nothing.

Usage: python check_environment.py
"""
import importlib
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
EXPERIMENT3 = os.path.normpath(os.path.join(ROOT, "..", "intersection"))

PORTS = {8080: "jacamo-rest", 2181: "JaCaMo platform", 9200: "MASPY coordinator",
         9201: "MASPY HTTP-MTP ACC", 7778: "JADE HTTP-MTP", 1099: "JADE platform",
         5222: "SPADE XMPP server",
         9700: "intersection control", 9710: "intersection fleet",
         9720: "intersection intruder"}

# Where scripts\java_nio_fix.bat points Java's AF_UNIX sockets. The two must match.
UDS_WORKAROUND = os.path.join(os.environ.get("SystemDrive", "C:") + os.sep, "tmp", "uds")

NIO_TEST = """
import java.nio.channels.*;
public class NioTest {
  public static void main(String[] a) {
    try { Pipe.open();     System.out.println("PIPE_OK"); }
    catch (Throwable e) { System.out.println("PIPE_FAILED " + e); }
    try { Selector.open(); System.out.println("SELECTOR_OK"); }
    catch (Throwable e) { System.out.println("SELECTOR_FAILED " + e); }
  }
}
"""

result = {}


def item(key, ok, text, detail=""):
    result[key] = ok
    print(f"  [{'OK ' if ok else 'X  '}] {text}")
    if detail:
        print(f"        {detail}")


def check_python():
    from importlib.metadata import PackageNotFoundError, version
    missing, versions = [], []
    # The module is imported as `maspy`, but the BDI framework's distribution is
    # `maspy-ml`; the `maspy` distribution on PyPI is a proteomics library.
    for package, dist in (("maspy", "maspy-ml"), ("aiohttp", "aiohttp"),
                          ("requests", "requests")):
        try:
            importlib.import_module(package)
        except ImportError:
            missing.append(dist)
            continue
        try:
            versions.append(f"{dist} {version(dist)}")
        except PackageNotFoundError:
            versions.append(f"{dist} ?")
    py = sys.version.split()[0]
    item("python", not missing,
         f"Python {py} with maspy-ml, aiohttp and requests",
         ("missing: " + ", ".join(missing) + "  ->  pip install " + " ".join(missing))
         if missing else ", ".join(versions))
    # Both distributions write into site-packages/maspy/ and the last install wins.
    # It works today only if maspy-ml went last; any reinstall of the other breaks it.
    try:
        other = version("maspy")
        print(f"        WARNING: the proteomics package `maspy` {other} is also installed and "
              "shares the folder -- see requirements.txt; `pip uninstall maspy` and then "
              "`pip install --force-reinstall --no-deps maspy-ml` removes the risk")
    except PackageNotFoundError:
        pass


def check_ports():
    busy = []
    for port, name in PORTS.items():
        s = socket.socket()
        s.settimeout(0.3)
        if s.connect_ex(("127.0.0.1", port)) == 0:
            busy.append(f"{port} ({name})")
        s.close()
    item("ports", not busy, "free ports (" + " ".join(str(p) for p in PORTS) + ")",
         ("busy: " + ", ".join(busy)
          + "  ->  leftover from a previous run; see 'netstat -ano' and 'taskkill /PID <pid> /F'")
         if busy else "")


def check_experiment3():
    ok = os.path.isfile(os.path.join(EXPERIMENT3, "validate.py"))
    item("experiment3", ok, "intersection next to incidents",
         "" if ok else f"not found at {EXPERIMENT3}")


def check_java():
    java = shutil.which("java")
    if not java:
        item("java", False, "Java installed", "java is not on the PATH")
        item("nio", False, "Java NIO (Selector) working", "without Java, it cannot be tested")
        return
    v = subprocess.run([java, "-version"], capture_output=True, text=True)
    line = (v.stderr or v.stdout).strip().splitlines()[0] if (v.stderr or v.stdout) else "?"
    item("java", True, "Java installed", line)

    folder = tempfile.mkdtemp(prefix="nio_")
    path = os.path.join(folder, "NioTest.java")
    with open(path, "w", encoding="ascii") as fh:
        fh.write(NIO_TEST)
    if nio_works(java, path):
        item("nio", True, "Java NIO (Pipe and Selector) working")
        return
    # The same test with the workaround scripts\java_nio_fix.bat applies before JaCaMo.
    # Without this second run the answer would be CANNOT on a machine where
    # start_demo.bat does work.
    if nio_works(java, path, [f"-Djdk.net.unixdomain.tmpdir={UDS_WORKAROUND}"]):
        item("nio", True, "Java NIO (Pipe and Selector) working",
             "only with the workaround, which scripts\\java_nio_fix.bat applies to JaCaMo "
             f"(-Djdk.net.unixdomain.tmpdir={UDS_WORKAROUND})")
        return
    item("nio", False, "Java NIO (Pipe and Selector) working",
         "FAILED, even with the workaround -- JaCaMo and Gradle will not work in this "
         "environment. See the demo script, 'Unable to establish loopback connection'.")


def nio_works(java, path, options=()):
    # JAVA_TOOL_OPTIONS is dropped so that each run tests exactly what it claims to.
    env = {k: v for k, v in os.environ.items() if k != "JAVA_TOOL_OPTIONS"}
    try:
        r = subprocess.run([java, *options, path], capture_output=True, text=True,
                           timeout=60, env=env)
        output = r.stdout + r.stderr
    except subprocess.TimeoutExpired:
        output = "timed out"
    return "PIPE_OK" in output and "SELECTOR_OK" in output


def check_jade():
    classes = os.path.join(ROOT, "Jade", "bin", "power_grid", "IncidentProvider.class")
    item("jade", os.path.isfile(classes), "JADE compiled",
         "" if os.path.isfile(classes) else "run the javac given in the demo script, 'Before you start'")


def check_gemini():
    sys.path.insert(0, HERE)
    try:
        import gemini_adapter as G
    except Exception as exc:
        item("gemini", False, "Gemini answering", f"could not import gemini_adapter: {exc}")
        return
    G._load_dotenv()
    if not os.environ.get("GEMINI_API_KEY"):
        item("gemini", False, "Gemini answering", "no GEMINI_API_KEY in Maspy/.env")
        return
    t0 = time.time()
    try:
        G.structure_incident("environment test: fallen pole on the street")
        dt = time.time() - t0
        item("gemini", True, "Gemini answering",
             f"{dt:.1f} s, model {G.LAST_MODEL}"
             + ("  (slow: the demonstration will take a while)" if dt > 30 else ""))
    except Exception as exc:
        item("gemini", False, "Gemini answering",
             f"failed after {time.time() - t0:.0f} s: {str(exc)[:120]}")


def main():
    print("=" * 78)
    print("  WHAT CAN BE DEMONSTRATED IN THIS ENVIRONMENT?")
    print("=" * 78)
    check_python()
    check_ports()
    check_experiment3()
    check_java()
    check_jade()
    check_gemini()

    r = result
    print()
    print("-" * 78)
    cleared = [
        ("intersection (python validate.py, ~20 s)",
         r["python"] and r["ports"] and r["experiment3"]),
        (f"C1 contribution block (validate.py {contribution_properties()})",
         r["python"] and r["ports"]),
        ("C1 live, with the four platforms",
         r["python"] and r["ports"] and r["java"] and r["nio"] and r["jade"]
         and r["gemini"]),
    ]
    for name, ok in cleared:
        print(f"  {'CAN      ' if ok else 'CANNOT   '} {name}")
    print("-" * 78)
    if not cleared[2][1] and cleared[0][1]:
        print("  Without C1 live, the demonstration stands on the first two.")
    print("  Not tested here: Gradle downloading dependencies (the 1st run needs")
    print("  internet) and JaCaMo coming up -- only start_demo.bat shows that.")


def contribution_properties() -> str:
    """The contribution block exactly as validate.py defines it.
    """
    try:
        import validate
        return " ".join(validate.BLOCKS["contribution"])
    except Exception:                      # the hint must never break the environment check
        return "P1 P3 ... (see BLOCKS in validate.py)"


if __name__ == "__main__":
    main()
