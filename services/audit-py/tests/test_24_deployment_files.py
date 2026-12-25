"""The image and the proposed Railway entry name what the program reads. Nothing is built or deployed here."""

import json
import re
from pathlib import Path

import config

ROOT = Path(__file__).resolve().parents[3]
IMAGE = (ROOT / "services/audit-py/Dockerfile").read_text()
PROPOSAL = (ROOT / "docs/rr/audit-desk-railway-proposal.md").read_text()


def needed() -> set[str]:
    try:
        config.load({})
    except config.WrongSettings as e:
        return {s.split(" ")[0] for s in e.sentences}
    raise AssertionError("an empty environment is not enough")


def test_the_proposal_names_every_setting_and_no_value_of_a_secret():
    env = dict(re.findall(r"^    ([A-Z_]+): (.+?),(?: //.*)?$", PROPOSAL, re.M))
    platform = {"PORT", "RAILWAY_RUN_UID", "AUDIT_BIND_ADDR"}
    assert set(env) == needed() | platform
    secret = {n for n in env if n.endswith(("_TOKEN", "_KEY"))}
    assert secret and {env[n] for n in secret} == {"preserve()"}
    assert env["AUDIT_DATA_DIR"] == '"/data/audit"' and "ENV AUDIT_DATA_DIR=/data/audit" in IMAGE


def test_the_image_starts_the_program_as_the_other_services_do():
    other = (ROOT / "services/client-portal-py/Dockerfile").read_text()

    def lines(text):
        return [x for x in text[text.index("\nFROM ") :].splitlines() if x and not x.startswith("#")]

    seo = lines((ROOT / "services/seo-py/Dockerfile").read_text())
    kept = seo[seo.index(next(x for x in seo if "maintenance/launcher.py" in x)) :]
    kept = kept[: kept.index("ENV BACKUP_LAUNCH_ENABLED=0") + 1]  # the dormant package of the backup, word for word
    assert "\n".join(kept) in "\n".join(lines(IMAGE)) and len(kept) > 15
    ours = [x for x in lines(IMAGE) if x not in lines(other) and x not in kept]
    assert [x.split(" ")[0] for x in ours] == ["COPY", "COPY", "WORKDIR", "ENV", "ENTRYPOINT"]
    start = json.loads(ours[-1].removeprefix("ENTRYPOINT "))
    assert start[1:5] == ["--port-var", "AUDIT_PORT", "--state-dir-var", "AUDIT_DATA_DIR"]
    assert start[5:] == ["--", "/opt/venv/bin/python", "-m", "api"]


def test_every_package_is_in_the_lock_the_image_installs():
    lock = (ROOT / "deploy/python/requirements.in").read_text().splitlines()
    mine = (ROOT / "services/audit-py/requirements.txt").read_text().split()
    assert [p for p in mine if p not in lock] == ["pytest==9.1.1"]
