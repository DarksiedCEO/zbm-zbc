"""Round 18 (class D): the module-level names of the sitting's code that are NOT pinned in oracle_tables.py, each with its
reason, and the gate5 files that are not part of a sitting. Literals only."""

EXCLUDED = {
    "sitting_runner._SELF_PATH": "where the file is", "sitting_runner._SELF_BYTES": "the file itself",
    "sitting_runner.SELF_SHA256": "the file's own hash: the frozen plan pins it",
    "sitting_runner._SNAP": "process state: the snapshot", "sitting_runner._HELD": "process state: held signals",
    "sitting_runner._WRITER": "process state: the question to the writer that was started",
    "sitting_runner._WINDOW": "process state: the interruptible window", "sitting_runner._DEADLINE": "process state: a halt's deadline",
    "provision_operator.STOPPING": "process state: a stop signal was seen", "sitting_runner.KEYSTORE": "the test seam (None)",
    "sitting_runner.NOBODY": "an Owners object without a run: round23_owners",
    "sitting_runner.LA_TZ": "a time zone object; LA, its name, is pinned", "credential_plan.name": "a loop variable",
    "sitting_runner.ROOT": "a path of this checkout", "sitting_runner.PRIVATE_ROOT": "a path in the home directory",
    "sitting_runner.DECISIONS": "a path of this checkout", "sitting_runner.REPO_ROOT": "a path of this checkout",
    "sitting_runner.GIT_REPO": "a path of this checkout", "freeze_plan.ROOT": "a path of this checkout",
    "phase_templates.ROOT": "a path of this checkout", "capacity_report.PROFILE": "a path of this checkout",
    "converged_values_readback.HERE": "a path of this checkout",
    "converged_values_readback.PRIVATE_ROOT": "a path in the home directory", "writer_binding.ROOT": "a path of this checkout",
    "sitting_runner.credential_plan": "a module", "sitting_runner.pt": "a module", "sitting_runner.freeze_plan": "a module",
    "sitting_runner.capacity_report": "a module", "sitting_runner.provision_operator": "a module",
    "freeze_plan.credential_plan": "a module", "freeze_plan.phase_templates": "a module", "provision_operator.c": "a module",
    "sitting_runner.url_credential": "freeze_plan's function", "sitting_runner.secretish": "freeze_plan's function",
    "sitting_runner.EvidenceKind": "a type", "writer_binding.safe_text": "freeze_plan's function",
    "credential_plan.HOW": "sentences on a screen, no rule: test_gate5_runner2_round24_how",
    "credential_plan.HOW_INSIDE": "sentences on a screen, no rule: test_gate5_runner2_round24_how",
    "credential_plan.HOW_ENDINGS": "sentences on a screen, no rule: test_gate5_runner2_round24_how",
    "credential_plan.HOW_BEHIND": "sentences on a screen, no rule: test_gate5_runner2_round24_how",
    "credential_plan.HOW_KEYS": "sentences on a screen, no rule: test_gate5_runner2_round24_how",
    "credential_plan.HOW_NONE": "sentences on a screen, no rule: test_gate5_runner2_round25_screen",
    "credential_plan.NO_STEP_BUT": "a sentence on a screen, no rule: test_gate5_runner2_round26_reserved",
    "credential_plan.STOP_TYPED": "a sentence on a screen, no rule: test_gate5_runner2_round26_stop_says",
    "credential_plan.STANDS": "sentences on a screen, no rule: test_gate5_runner2_round25_screen",
    "credential_plan.LANDED": "sentences on a screen, no rule: test_gate5_runner2_round25_screen",
    "sitting_runner.WHAT_WAS_READ": "sentences on a screen, no rule: test_gate5_runner2_round24_how",
}

NOT_IN_A_SITTING = {
    "binding_proposal.py": "a proposal generator", "compliance_commission.py": "runs inside the pinned image; its bytes are pinned",
    "provisioning_session.py": "never started by the runner", "report_cli.py": "client reports", "report_delivery.py": "client reports",
    "report_transport.py": "client reports", "topology_validator.py": "a build-time validator"}
