"""Runs code the agent writes in an isolated process that only sees this client's data."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .config import get_settings
from .data_access import DATASETS, DataStore

TIMEOUT_S = 15
MAX_OUTPUT_CHARS = 12000

# Runner is generated per run with fixed paths so the agent code cannot widen access.
RUNNER_TEMPLATE = r"""
import sys, os, json, io, traceback, pathlib
sys.dont_write_bytecode = True
# Modules the agent's code may use, imported BEFORE the hook so that loading compiled
# bytecode (marshal) can stay blocked afterwards.
import math, statistics, collections, datetime, zoneinfo, itertools, functools, operator, re
import csv, decimal, fractions, heapq, bisect, string, textwrap, random, copy, pprint
import dataclasses, typing, enum
PRELOADED = sorted(m for m in sys.modules if not m.startswith("_") and "." not in m)

def _make_hook(_root=__ROOT__, _ro=__READ_ONLY__, _isinstance=isinstance, _str=str,
               _bytes=bytes, _int=int, _type=type, _path_types=(pathlib.PurePosixPath,
               pathlib.PosixPath, pathlib.Path), _perm=PermissionError, _imp=ImportError,
               _wflags=os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC,
               _blocked_mods=__BLOCKED_MODULES__, _blocked_events=__BLOCKED_EVENTS__):
    # Everything the hook uses is bound above as an immutable default (changing a
    # function's defaults or code is itself blocked below). Path checks are plain string
    # operations, so monkey-patching os.path cannot fool them.
    def _norm(path, _root=_root, _isinstance=_isinstance, _str=_str, _bytes=_bytes,
              _path_types=_path_types, _type=_type, _perm=_perm):
        if _isinstance(path, _bytes):
            path = path.decode("utf-8", "surrogateescape")
        elif _type(path) in _path_types:
            path = _str(path)
        elif not _isinstance(path, _str) or _type(path) is not _str:
            raise _perm("Sandbox: unsupported path type.")
        if not path.startswith("/"):
            path = _root + "/" + path
        parts = []
        for seg in path.split("/"):
            if seg in ("", "."):
                continue
            if seg == "..":
                if parts:
                    parts.pop()
            else:
                parts.append(seg)
        return "/" + "/".join(parts)

    def _allowed(p, write, _root=_root, _ro=_ro):
        if p == _root or p.startswith(_root + "/"):
            return True
        if not write:
            for r in _ro:
                if p == r or p.startswith(r + "/"):
                    return True
        return False

    def hook(event, args, _norm=_norm, _allowed=_allowed, _isinstance=_isinstance,
             _int=_int, _str=_str, _perm=_perm, _imp=_imp, _wflags=_wflags,
             _blocked_mods=_blocked_mods, _blocked_events=_blocked_events):
        if event == "open":
            path = args[0]
            if path is None or _isinstance(path, _int):
                return
            mode = args[1] if len(args) > 1 else None
            flags = args[2] if len(args) > 2 else 0
            write = (_isinstance(mode, _str) and ("w" in mode or "a" in mode or "x" in mode
                                                 or "+" in mode)) or \
                    (_isinstance(flags, _int) and (flags & _wflags) != 0)
            if not _allowed(_norm(path), write):
                raise _perm("Sandbox: access to " + _str(path) + " is not allowed. Only this "
                            "client's data in ./data is available.")
        elif event in ("os.listdir", "os.scandir", "glob.glob", "os.walk"):
            target = args[0] if args and args[0] is not None else "."
            if not _isinstance(target, _int) and not _allowed(_norm(target), False):
                raise _perm("Sandbox: listing " + _str(target) + " is not allowed.")
        elif event == "import":
            if args[0].split(".")[0] in _blocked_mods:
                raise _imp("Sandbox: module " + args[0] + " is not allowed.")
        elif event == "marshal.loads" or event == "marshal.load":
            raise _imp("Sandbox: only pre-loaded standard-library modules can be imported "
                       "(e.g. math, statistics, collections, datetime, zoneinfo, itertools, "
                       "re, csv, decimal, json).")
        elif event == "object.__setattr__":
            if len(args) > 1 and args[1] in ("__code__", "__defaults__", "__kwdefaults__"):
                raise _perm("Sandbox: changing a function's code is not allowed.")
        elif event.startswith(_blocked_events):
            raise _perm("Sandbox: " + event + " is not allowed.")
    return hook

ROOT = __ROOT__
DATASETS = sorted(f[:-5] for f in os.listdir(os.path.join(ROOT, "data")) if f.endswith(".json"))
_loaded = []
_emitted = {"value": None}

def load(name):
    # Rows (a list of dicts) of one dataset of this client, e.g. load('ads_campaign_daily').
    # load('meta') returns the client's metadata dict.
    if name not in DATASETS:
        raise ValueError("Unknown dataset " + repr(name) + ". Available: " + repr(DATASETS))
    with open(os.path.join(ROOT, "data", name + ".json")) as f:
        data = json.load(f)
    if name not in _loaded:
        _loaded.append(name)
    return data

def emit(obj):
    # Record the result (JSON-serialisable). Its numbers are the figures you may quote.
    _emitted["value"] = obj

code = open(os.path.join(ROOT, "agent_code.py")).read()
sys.addaudithook(_make_hook())     # from here on every guarded operation is checked
del _make_hook
out = io.StringIO()
real_stdout, sys.stdout = sys.stdout, out
error = None
try:
    exec(compile(code, "agent_code.py", "exec"),
         {"__name__": "__main__", "load": load, "emit": emit, "DATASETS": DATASETS})
except BaseException:
    error = traceback.format_exc(limit=3)
sys.stdout = real_stdout
try:
    result = json.loads(json.dumps(_emitted["value"], default=str))
except Exception as e:
    result, error = None, (error or "") + "\nemit() value is not JSON-serialisable: " + str(e)
real_stdout.write(json.dumps({"stdout": out.getvalue(), "result": result,
                              "loaded": _loaded, "error": error}) + "\n")
"""

BLOCKED_MODULES = ("socket", "_socket", "ssl", "_ssl", "subprocess", "_posixsubprocess",
                   "multiprocessing", "_multiprocessing", "ctypes", "_ctypes", "asyncio",
                   "selectors", "select", "mmap", "pty", "fcntl", "resource", "gc")
BLOCKED_EVENTS = ("socket.", "subprocess.", "os.system", "os.exec", "os.spawn",
                  "os.posix_spawn", "os.fork", "os.forkpty", "os.kill", "os.killpg",
                  "ctypes.", "os.remove", "os.unlink", "os.rmdir", "os.rename", "os.replace",
                  "os.symlink", "os.link", "os.chmod", "os.chown", "os.truncate", "os.chdir",
                  "os.chroot", "os.putenv", "os.unsetenv", "shutil.", "webbrowser.",
                  "urllib.Request", "sys.settrace", "sys.setprofile", "sys._getframe",
                  "sys.addaudithook", "pty.", "mmap.", "code.__new__")


def _runner_source(root: str) -> str:
    import sysconfig
    ro = {os.path.realpath(sysconfig.get_paths()[k]) for k in ("stdlib", "platstdlib")}
    if os.path.isdir("/usr/share/zoneinfo"):  # time zone files and their real paths, the hook compares plain strings
        ro.add("/usr/share/zoneinfo")
        ro.add(os.path.realpath("/usr/share/zoneinfo"))
    ro = tuple(sorted(ro))
    return (RUNNER_TEMPLATE.replace("__ROOT__", repr(root)).replace("__READ_ONLY__", repr(ro))
            .replace("__BLOCKED_MODULES__", repr(BLOCKED_MODULES))
            .replace("__BLOCKED_EVENTS__", repr(BLOCKED_EVENTS)))


def _os_sandbox(root: str) -> tuple[list[str], str]:
    """OS level sandbox command that blocks the fixtures folder, secrets and network."""
    fixtures = os.path.realpath(get_settings().fixtures_dir)
    env_file = os.path.realpath(".env")
    if sys.platform == "darwin" and shutil.which("sandbox-exec"):
        profile = ("(version 1)(allow default)(deny network*)"
                   f'(deny file-read* file-write* (subpath "{fixtures}"))'
                   f'(deny file-read* file-write* (literal "{env_file}"))'
                   "(deny file-write*)"
                   f'(allow file-write* (subpath "{root}") (literal "/dev/null"))')
        return ["sandbox-exec", "-p", profile], "macOS sandbox-exec (fixtures, .env, network, writes denied)"
    if shutil.which("bwrap"):
        cmd = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--tmpfs", fixtures,
               "--bind", root, root, "--unshare-net", "--die-with-parent"]
        if os.path.exists(env_file):
            cmd += ["--ro-bind", "/dev/null", env_file]
        return cmd, "bubblewrap (fixtures hidden, .env hidden, no network, read-only fs)"
    return [], ""


def _limits():  # runs in the child before exec
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_CPU, (TIMEOUT_S, TIMEOUT_S))
        resource.setrlimit(resource.RLIMIT_FSIZE, (20_000_000, 20_000_000))
        resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    except Exception:
        pass


def run_python(store: DataStore, code: str) -> dict:
    """Run code against this client's data only and report what happened."""
    with tempfile.TemporaryDirectory(prefix="agent-sbx-") as tmp:
        root = os.path.realpath(tmp)
        (Path(root) / "data").mkdir()
        for ds in DATASETS:
            (Path(root) / "data" / f"{ds}.json").write_text(json.dumps(store.rows(ds)))
        (Path(root) / "data" / "meta.json").write_text(json.dumps(store.meta()))
        (Path(root) / "runner.py").write_text(_runner_source(root))
        (Path(root) / "agent_code.py").write_text(code)
        prefix, os_layer = _os_sandbox(root)
        if not os_layer and os.getenv("SANDBOX_ALLOW_WITHOUT_OS_ISOLATION", "") != "1":
            # Fail closed, without an OS sandbox the code is not run at all.
            return {"stdout": "", "result": None, "loaded": [], "isolation": [],
                    "error": "run_python is disabled on this machine: no OS-level sandbox is "
                             "available (macOS sandbox-exec, or Linux bubblewrap: apt install "
                             "bubblewrap). Answer with the other tools instead. (An operator can "
                             "set SANDBOX_ALLOW_WITHOUT_OS_ISOLATION=1 to accept the weaker "
                             "in-process isolation.)"}
        layers = ["separate process with a copy of this client's data only",
                  "audit hook (file, network, subprocess, ctypes)",
                  "empty environment, isolated Python, CPU/time limits"]
        if os_layer:
            layers.insert(1, os_layer)
        try:
            proc = subprocess.run(
                prefix + [sys.executable, "-I", "-S", "-B", str(Path(root) / "runner.py")],
                cwd=root, env={"LANG": "C.UTF-8"}, capture_output=True, text=True,
                timeout=TIMEOUT_S + 5, preexec_fn=_limits)
        except subprocess.TimeoutExpired:
            return {"stdout": "", "result": None, "loaded": [], "isolation": layers,
                    "error": f"Stopped: took longer than {TIMEOUT_S + 5}s."}
        try:
            out = json.loads(proc.stdout.strip().splitlines()[-1])
        except (json.JSONDecodeError, IndexError):
            if proc.returncode in (-24, -9):  # killed by the CPU limit
                msg = f"Stopped: used more than {TIMEOUT_S}s of CPU time."
            else:
                msg = f"Sandbox failed (exit {proc.returncode}): {(proc.stderr or '')[-1500:]}"
            out = {"stdout": "", "result": None, "loaded": [], "error": msg}
    for key in ("stdout", "error"):  # never show host paths to the model
        if out.get(key):
            out[key] = out[key].replace(root, "<sandbox>").replace(tmp, "<sandbox>")
    if len(out.get("stdout") or "") > MAX_OUTPUT_CHARS:
        out["stdout"] = out["stdout"][:MAX_OUTPUT_CHARS] + "\n...[truncated]"
    out["isolation"] = layers
    return out
