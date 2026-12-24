"""ADR 0055 info item (6431e98 red team): the approval token must never equal the service's own bearer.

ApprovalGate.build refuses an approval token equal to the service token. In signed mode (`on`) api._REQUIRED_TOKEN is
None, so that guard compared against None and could not fire; it must compare against the configured legacy bearer
(ZBM_SERVICE_TOKEN) whenever one is set. Fake tokens only.
"""

from __future__ import annotations

import os
import secrets

import pytest

from test_svc_identity import load_api

CALLERS = ("orchestrator", "onboarding", "operator")


def _keys() -> dict:
    return {c: [{"kid": f"{c[:4]}-a", "key": secrets.token_hex(32)}] for c in CALLERS}


def _approval_file(tmp_path, value: str) -> str:
    p = tmp_path / "approval.token"
    p.write_text(value, encoding="utf-8")
    os.chmod(p, 0o600)
    return str(p)


@pytest.mark.parametrize("mode", ["on", None])
def test_approval_token_equal_to_the_legacy_bearer_is_not_configured(monkeypatch, tmp_path, mode):
    bearer = "fake-bearer-" + secrets.token_hex(8)
    mod = load_api(monkeypatch, mode, _keys() if mode else None, ZBM_SERVICE_TOKEN=bearer,
                   RR_FIX_APPROVAL_TOKEN_FILE=_approval_file(tmp_path, bearer))
    assert not mod.FIXER._gate.configured, f"mode={mode}: approval token equal to ZBM_SERVICE_TOKEN was accepted"


@pytest.mark.parametrize("mode", ["on", None])
def test_distinct_approval_token_is_configured(monkeypatch, tmp_path, mode):
    # Twin (C7): the same setup with a different approval token configures the gate, so the rule above can fail.
    bearer = "fake-bearer-" + secrets.token_hex(8)
    mod = load_api(monkeypatch, mode, _keys() if mode else None, ZBM_SERVICE_TOKEN=bearer,
                   RR_FIX_APPROVAL_TOKEN_FILE=_approval_file(tmp_path, "fake-approval-" + secrets.token_hex(8)))
    assert mod.FIXER._gate.configured
