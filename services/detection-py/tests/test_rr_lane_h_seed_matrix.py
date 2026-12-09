"""Lane H integration E2E over 5 seeds x 3 leak mixes, against the generator's manifest (FAKE data, no network).

For every (seed, mix): Lane D's CLI generates the store -> a fake Shopify serves it -> POST /stores/sync and
/stores/snapshot (the real store connector, catalog reads on) -> POST /agents/broken-store-flows/detect -> the
grader compares the findings with the manifest (every detectable leak found exactly once, expected misses listed,
no control flagged). Then, for each detectable leak: the same store after a person repaired that leak (CLI
``--repair``) is read and the finding is re-checked through POST /revenue-recovery/recheck on the held snapshot:
``fixed``; the unrepaired store re-checked: ``not_fixed``.
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest

from _sandbox_admin import load_store
from _store_fakes import TOKEN, conn, write_connections, write_secret
from sandbox_store.grade import expectations, grade
from store_connector.config import HARD_MAX_SYNCS_PER_DAY
from test_rr_integration_e2e import SEED, T_RECHECK, T_SCAN, cli, human_applied_fix
from test_rr_lane_h_aegis_fix1 import CLIENT_A, SHOP_A, TwoStores, body_of

SEEDS = (SEED, 0, 7, 1013, 90210)
MIXES = {
    "default": [],
    "one_each": [f"--leak={k}=1" for k in ("no_purchasable_variant", "zero_or_missing_price", "dead_link",
                                           "unaddable_to_cart")],
    "heavy": ["--leak=no_purchasable_variant=4", "--leak=zero_or_missing_price=4", "--leak=dead_link=6",
              "--leak=unaddable_to_cart=2"],
}


def generate(out: Path, seed: int, mix: list[str], repair: str | None = None) -> Path:
    args = ["devtools/sandbox_store.py", "generate", "--seed", str(seed), "--out", str(out), *mix]
    if repair:
        args += ["--repair", repair]
    done = cli(*args)
    assert done.returncode == 0, done.stderr
    return out


@pytest.fixture()
def rig(tmp_path, monkeypatch) -> TwoStores:
    """TwoStores with client A allowed the most syncs a day the connector takes (each re-check needs a read)."""
    two = TwoStores(tmp_path, monkeypatch)
    token = write_secret(tmp_path, "matrix.token", TOKEN)
    write_connections(tmp_path, [{**conn(CLIENT_A, SHOP_A, token, syncs_per_day=HARD_MAX_SYNCS_PER_DAY),
                                  "catalog_reads": True}])
    return two


def at(n: int, k: int):
    """The k-th read (0, 1) for the n-th leak: at most 20 reads a day, all before today."""
    return T_RECHECK + timedelta(days=(2 * n + k) // 20, minutes=2 * n + k)


@pytest.mark.parametrize("mix", sorted(MIXES))
@pytest.mark.parametrize("seed", SEEDS)
def test_findings_match_the_manifest_and_each_repair_rechecks_fixed(tmp_path, rig, seed, mix):
    planted = generate(tmp_path / "planted", seed, MIXES[mix])
    manifest = json.loads((planted / "manifest.json").read_text())
    findings = rig.findings(CLIENT_A, rig.read(CLIENT_A, SHOP_A, load_store(planted), T_SCAN))
    graded = grade(manifest, findings)
    assert graded.exact, (seed, mix, graded)
    expected = [e for e in expectations(manifest) if e.miss_reason is None]
    assert expected, (seed, mix)
    for n, e in enumerate(expected):
        (finding,) = [f for f in findings if (f["methodology_id"], f["entity_id"]) == (e.methodology_id, e.entity_id)]
        fix = human_applied_fix(finding, fix_id=f"fix-m-{n}", steps=["Repaired by hand in the admin."])
        repaired = generate(tmp_path / f"repaired-{e.leak_id}", seed, MIXES[mix], e.leak_id)
        later = rig.read(CLIENT_A, SHOP_A, load_store(repaired), at(n, 0))
        r = rig.recheck(finding, fix, body_of(later))
        assert r.status_code == 200, r.text
        assert (r.json()["status"], r.json()["reason"]) == ("fixed", "leak_absent_catalog_read_whole"), e
        again = rig.read(CLIENT_A, SHOP_A, load_store(planted), at(n, 1))
        r = rig.recheck(finding, {**fix, "fix_id": f"fix-m-{n}-b"}, body_of(again))
        assert (r.json()["status"], r.json()["reason"]) == ("not_fixed", "leak_present_after_fix"), e


def test_a_repaired_store_passes_lane_ds_regeneration_check(tmp_path):
    """Lane D's plan accepts only what the generator produces (a98b9ab); a repaired store records its repairs in the
    manifest config, and regeneration passes them back, so the plan still accepts it (Lane H merge of Lane D)."""
    repaired = generate(tmp_path / "repaired", SEED, [], "L003")
    assert json.loads((repaired / "manifest.json").read_text())["config"]["repairs"] == ["L003"]
    done = cli("devtools/sandbox_store.py", "plan", "--store", str(repaired), "--shop",
               "ra4p-patbtc-gs.myshopify.com", "--out", str(tmp_path / "plan.json"))
    assert done.returncode == 0, done.stderr
    planted = generate(tmp_path / "planted", SEED, [])
    assert "repairs" not in json.loads((planted / "manifest.json").read_text())["config"]
