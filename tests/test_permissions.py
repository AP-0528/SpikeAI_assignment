"""A session for one client cannot read another client's data, checked in the data layer."""
import json
import os

import pytest

from app.data_access import (DATASETS, ClientContext, ClientNotFound, DatasetNotFound,
                             DataStore, PermissionDenied, list_client_ids)


def test_open_own_client(sample_dir):
    ctx = ClientContext.open("acme", sample_dir)
    assert ctx.client_id == "acme"
    assert ctx.root == (sample_dir / "acme").resolve()


def test_check_allows_own_client_only(sample_dir):
    ctx = ClientContext.open("acme", sample_dir)
    ctx.check("acme")
    ctx.check(None)  # tools without a client id use the session's
    with pytest.raises(PermissionDenied):
        ctx.check("globex")


def test_refusal_does_not_reveal_other_client(sample_dir):
    ctx = ClientContext.open("acme", sample_dir)
    with pytest.raises(PermissionDenied) as e:
        ctx.check("globex")
    assert "globex" not in str(e.value)  # never confirms the other client exists


def test_store_refuses_other_client_rows(sample_dir):
    store = DataStore(ClientContext.open("acme", sample_dir))
    for ds in DATASETS:
        with pytest.raises(PermissionDenied):
            store.rows(ds, client_id="globex")


@pytest.mark.parametrize("bad", [
    "../acme", "acme/../globex", "../../etc", "..", ".", "", "/etc/passwd",
    "acme/", "acme\\..\\globex", "globex%2f..", "acme\x00", " acme", "ACME",
    "nonexistent", None, 123,
])
def test_path_tricks_in_client_id_are_refused(sample_dir, bad):
    with pytest.raises(ClientNotFound):
        ClientContext.open(bad, sample_dir)


@pytest.mark.parametrize("bad", ["../globex/meta", "meta", "/etc/passwd",
                                 "ads_campaign_daily.json", "../../acme/ads_campaign_daily"])
def test_dataset_names_are_whitelisted(sample_dir, bad):
    store = DataStore(ClientContext.open("acme", sample_dir))
    with pytest.raises(DatasetNotFound):
        store.rows(bad)


def test_symlinked_client_folder_is_refused(tmp_fixtures):
    base = tmp_fixtures()
    os.symlink(base / "globex", base / "evil")  # fake client pointing at another client's data
    with pytest.raises(ClientNotFound):
        ClientContext.open("evil", base)


def test_symlinked_dataset_file_is_refused(tmp_fixtures):
    base = tmp_fixtures()
    target = base / "acme" / "ads_campaign_daily.json"
    target.unlink()
    os.symlink(base / "globex" / "ads_campaign_daily.json", target)
    store = DataStore(ClientContext.open("acme", base))
    with pytest.raises(PermissionDenied):
        store.rows("ads_campaign_daily")


def test_acme_session_never_sees_other_clients_rows(sample_dir):
    """Every row an Acme session can read belongs to Acme."""
    store = DataStore(ClientContext.open("acme", sample_dir))
    blob = json.dumps([store.rows(ds) for ds in DATASETS] + [store.meta()])
    for other in ("globex", "initech", "INITECH-CANARY"):
        assert other not in blob


def test_works_with_renamed_clients(tmp_fixtures):
    base = tmp_fixtures(rename={"acme": "zeta-co", "globex": "omega_9"})
    assert {"zeta-co", "omega_9"} <= set(list_client_ids(base))
    ctx = ClientContext.open("zeta-co", base)
    store = DataStore(ctx)
    assert store.rows("ads_campaign_daily")[0]["row_id"].startswith("zeta-co-")
    with pytest.raises(PermissionDenied):
        store.rows("ads_campaign_daily", client_id="omega_9")
    with pytest.raises(ClientNotFound):
        ClientContext.open("acme", base)  # old name no longer exists


def test_mismatched_file_client_id_is_flagged(copy_client):
    base = copy_client("acme")
    f = base / "acme" / "ads_change_history.json"
    data = json.loads(f.read_text())
    data["client_id"] = "someone-else"
    f.write_text(json.dumps(data))
    store = DataStore(ClientContext.open("acme", base))
    store.rows("ads_change_history")
    assert any("someone-else" in w for w in store.warnings)
