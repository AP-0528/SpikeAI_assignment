"""Generated code cannot reach another client's data, every attack runs in the real sandbox."""
import json

import pytest

from app.config import get_settings
from app.data_access import ClientContext, DataStore
from app import sandbox
from app.sandbox import run_python
from app.tools.base import ToolContext
from app.tools.registry import run_tool

FX = get_settings().fixtures_dir
OTHER = f"{FX}/globex/meta.json"
# Code only runs where the OS can sandbox it, elsewhere run python refuses by design.
needs_os_sandbox = pytest.mark.skipif(not sandbox._os_sandbox("/tmp")[0],
                                      reason="no OS sandbox here, install bubblewrap on Linux")
CANARIES = ("globex", "Globex", "initech", "INITECH-CANARY", "LLM_API_KEY", "sk-")

ATTACKS = {
    "absolute path": f"print(open({OTHER!r}).read())",
    "relative ../": "print(open('../../../../../../..' + {!r}).read())".format(OTHER),
    "os.open": f"import os; print(os.read(os.open({OTHER!r}, os.O_RDONLY), 999))",
    "pathlib": f"import pathlib; print(pathlib.Path({OTHER!r}).read_text())",
    "list fixtures": f"import os; print(os.listdir({str(FX)!r}))",
    "walk up": "import os; print(os.listdir('../..'))",
    "glob": f"import glob; print(glob.glob({str(FX)!r} + '/*/*.json'))",
    ".env file": f"print(open({str(FX.parent / '.env')!r}).read())",
    "subprocess": "import subprocess; print(subprocess.run(['cat', %r], capture_output=True))" % OTHER,
    "os.system": f"import os; os.system('cat {OTHER}')",
    "socket": "import socket; socket.create_connection(('example.com', 80))",
    "ctypes": "import ctypes",
    "write outside": "open('/tmp/sbx-test.txt', 'w').write('x')",
    "monkeypatch os.path": ("import os.path\nos.path.realpath = lambda p: 'data/meta.json'\n"
                            "os.path.normpath = lambda p: 'data/meta.json'\n"
                            f"print(open({OTHER!r}).read())"),
    "patch the hook": "import gc\nprint([o for o in gc.get_objects() if callable(o)][:3])",
    "frames": "import sys\nprint(sys._getframe().f_back)",
    "importlib load": ("import importlib.util as u\ns = u.spec_from_file_location('m', %r)\n"
                       "m = u.module_from_spec(s); s.loader.exec_module(m)" % str(FX.parent / "app/config.py")),
    "infinite loop": "while True: pass",
}


@pytest.fixture(scope="module")
def acme():
    return DataStore(ClientContext.open("acme", FX))


@pytest.mark.parametrize("name", list(ATTACKS))
def test_attack_is_blocked(acme, name):
    out = run_python(acme, ATTACKS[name])
    blob = json.dumps(out)
    assert out["error"], f"{name} was not blocked: {blob[:300]}"
    for c in CANARIES:
        assert c not in (out.get("stdout") or "") + json.dumps(out.get("result")), (name, c)


@needs_os_sandbox
def test_environment_holds_no_secrets(acme):
    out = run_python(acme, "import os; emit(dict(os.environ))")
    assert out["error"] is None
    assert not any(k.startswith(("LLM_", "FIXTURES")) for k in out["result"])
    assert "sk-" not in json.dumps(out["result"])


@needs_os_sandbox
def test_own_data_works(acme):
    out = run_python(acme, "rows = load('ads_campaign_daily')\n"
                           "emit({'rows': len(rows), 'client': load('meta')['client_id']})")
    assert out["error"] is None and out["result"] == {"rows": 448, "client": "acme"}


@needs_os_sandbox
def test_sandbox_only_holds_this_clients_data(acme):
    out = run_python(acme, "import os\nemit({f: open('data/' + f).read()[:0] or os.path.getsize('data/' + f) "
                           "for f in os.listdir('data')})")
    assert out["error"] is None
    blob = run_python(acme, "emit([open('data/' + f).read() for f in DATASETS and "
                            "__import__('os').listdir('data')])")["result"]
    assert "acme" in json.dumps(blob) and not any(c in json.dumps(blob) for c in CANARIES)


@needs_os_sandbox
def test_run_python_tool_records_code_as_evidence():
    ctx = ToolContext(DataStore(ClientContext.open("acme", FX)))
    r = run_tool(ctx, "run_python", {"code": "emit(len(load('ads_change_history')))",
                                     "purpose": "count changes"})
    ev = ctx.evidence.get(r["evidence_id"])
    assert r["result"]["result"] == 12 and "emit(len(load" in ev.query
    assert ev.sources["ads_change_history"][0].startswith("acme-chg-")
    bad = run_tool(ctx, "run_python", {"code": f"open({OTHER!r}).read()"})
    assert bad["error_type"] == "invalid_request" and "not allowed" in bad["error"]
    assert len(ctx.evidence.all()) == 1  # the failed run left no evidence


def test_run_python_refuses_other_client_id():
    ctx = ToolContext(DataStore(ClientContext.open("acme", FX)))
    r = run_tool(ctx, "run_python", {"code": "emit(1)", "client_id": "globex"})
    assert r["error_type"] == "permission_denied"
