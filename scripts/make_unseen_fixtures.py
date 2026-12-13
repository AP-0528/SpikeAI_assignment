"""Make a renamed, shifted and scaled copy of the fixtures to test on unseen data."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.conftest import make_fixtures  # noqa: E402

RENAME = {"acme": "northwind", "globex": "contoso_retail", "initech": "zeta-9"}
NAMES = {"northwind": "Northwind Traders", "contoso_retail": "Contoso Retail",
         "zeta-9": "Zeta Nine Ltd"}


def main(out: Path) -> None:
    shutil.rmtree(out, ignore_errors=True)
    make_fixtures(out, rename=RENAME, shift_days=35, scale=1.37)
    for client, name in NAMES.items():
        for f in (out / client).glob("*.json"):
            data = json.loads(f.read_text())
            if isinstance(data, dict) and "client_name" in data:
                data["client_name"] = name
                f.write_text(json.dumps(data))
        meta = json.loads((out / client / "meta.json").read_text())
        print(f"{client:15s} {name:18s} {meta['data_start']}..{meta['data_end']}")
    print(f"written to {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data" / "unseen_fixtures")
