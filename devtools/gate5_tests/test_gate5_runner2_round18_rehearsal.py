"""Round 18, class A (brief gate5-runner2-round18.md): every step after production-branch-repoint is rehearsed in memory with
the runner's own checks before anything that cannot be undone. The table at the end classifies EVERY refusal code a later
step's checks can reach (walked from the source): either a mutated plan, baseline, git or key store makes the rehearsal refuse
it, or it is on the list of what cannot be known early, with the reason. A new code without an entry fails."""
import ast
import collections
import contextlib
import copy
import datetime as dt
import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parents[1]
GATE5 = REPO / "deploy/gate5"
sys.path.insert(0, str(GATE5))
sys.path.insert(0, str(TESTS))
import freeze_plan as fp  # noqa: E402
import sitting_runner as sr  # noqa: E402
import oracle_facts as O  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round13 as r13  # noqa: E402
from table_pins import K  # noqa: E402

U = dt.timezone.utc
refused, svc = r13.refused, r13.svc
REPOINT = "production-branch-repoint"
SITTING = [s["name"] for s in K.sitting_runner.STEPS if s["name"] != "admission"]


def frozen_with(change=lambda b: None):
    b, _ = rs.live_shape_export("sitting", captured=rs.captured_at(-5))
    change(b)
    return fp.freeze(json.dumps(b), rs.reviewed_head())


def name(service, *more, drop=()):
    def change(b):
        x = svc(b, service)
        x["variableNames"] = sorted((set(x["variableNames"]) | set(more)) - set(drop))
    return change


def ops(frozen, phase):
    return next(p for p in frozen["phases"] if p["name"] == phase)["operations"]


def latch(step):
    import hashlib
    t = json.loads(json.dumps(sr.provision_operator.AUTHORIZED_TARGET))
    return {hashlib.sha256((step + ":" + t["project_id"] + ":" + t["environment_id"]).encode()).hexdigest(): "another-run"}


def plan_with(change):
    f = frozen_with()
    change(f)
    return f


def keep(phase, wanted):
    return lambda f: ops(f, phase).__setitem__(slice(None), [o for o in ops(f, phase) if wanted(o)])


def set_op(phase, tool, key, value):
    """The first `tool` operation of the phase gets `key` = value."""
    return lambda f: next(o for o in ops(f, phase) if o["tool"] == tool)["arguments"].__setitem__(key, value)


def pinned(key, value):
    return lambda f: f["input_sha256"].__setitem__(key, value)


def templates_with(change):
    """The runner's own phase templates, changed (they decide what a later step must show)."""
    t = copy.deepcopy(sr.templates())
    change({"phases": t["phases"]})
    return patch.object(sr, "templates", lambda: t)


NOT_CONVERGING = lambda f: patch.object(sr, "plan_converges", lambda g: None)  # noqa: E731
# code -> (the step that would refuse it, the plan, the patches, rehearse() arguments). Every row is run.
EARLY = {
    "COMPLIANCE_LEGAL_URL_PRESENT": ("secret-commit", lambda: frozen_with(name("compliance", "COMPLIANCE_LEGAL_URL"))),
    "LEDGER_SWITCH_COMPLIANCE_NAMES": ("ledger-switch", lambda: frozen_with(name("compliance", "COMPLIANCE_BIND_ADDR"))),
    "LEDGER_LOG_PATH_ABSENT": (REPOINT, lambda: frozen_with(name("ledger", drop=["LEDGER_LOG_PATH"]))),
    "PLAN_LEDGER_LOG_PATH": (REPOINT, lambda: plan_with(lambda f: next(o for o in ops(f, "ledger-switch") if "LEDGER_LOG_PATH" in o["arguments"].get("variables", {}))[
        "arguments"]["variables"].pop("LEDGER_LOG_PATH"))),
    "WRITER_PRECHECK:*": ("secret-provision", lambda: frozen_with(name("ledger", drop=["LEDGER_CALLERS"]))),
    "ONE_TIME_STEP_ALREADY_STARTED": ("compliance-commission", frozen_with, (), {"latches": latch("compliance-commission")}),
    "OPEN_DECISIONS:*": ("routing", frozen_with, lambda: [patch.object(sr, "open_blockers", lambda n: ["D99"] if n == "routing" else [])]),
    "TZDATA_UNAVAILABLE": ("closed-configuration", frozen_with, lambda: [patch.object(sr, "LA_TZ", None)]),
    "WRITER_TARGET_NOT_RUN_TARGET": ("secret-provision", frozen_with, lambda: [patch.object(
        sr.provision_operator, "AUTHORIZED_TARGET", {**sr.provision_operator.AUTHORIZED_TARGET, "project_id": "x"})]),
    "BASELINE_STALE:STOP_AND_CONTACT_THE_COORDINATOR_NO_FRESH_RUN_RECOVERY": (
        "closed-configuration", frozen_with, lambda: [patch.object(sr, "BASELINE_MAX_GAP", dt.timedelta(seconds=1))]),
    "FIRST_DUE_TOO_SOON": ("secret-provision", frozen_with, lambda: [patch.object(sr, "FIRST_DUE_MARGIN", dt.timedelta(days=3))]),
    "FIRST_DUE_IN_PAST": ("secret-provision", frozen_with, lambda: [patch.object(sr, "first_due_for", lambda now: 1_000_000_000)]),
    # the frozen plan's own operations
    "PLAN_DOES_NOT_CONVERGE:*": ("baseline", lambda: plan_with(keep("closed-configuration", lambda o: o["tool"] != "delete_variables"))),
    "CONVERGE_VALUES_SCHEMA:*": ("closed-configuration", lambda: plan_with(lambda f: next(
        o for o in ops(f, "closed-configuration") if o["tool"] == "set_variables")["arguments"]["variables"].pop("PORT"))),
    "CONVERGE_VALUE:*:*": ("closed-configuration", lambda: plan_with(lambda f: next(
        o for o in ops(f, "closed-configuration") if o["tool"] == "set_variables")["arguments"]["variables"].update(PORT="1"))),
    "CONVERGE_FIRST_DUE_NOT_READ_BACK": ("closed-configuration", lambda: plan_with(lambda f: [
        o["arguments"]["variables"].update(BACKUP_FIRST_DUE_UTC_SECONDS="1764154800") for o in ops(f, "closed-configuration")
        if "BACKUP_FIRST_DUE_UTC_SECONDS" in o["arguments"].get("variables", {})])),
    "CONVERGE_BEGIN_DRIFT:*": ("closed-configuration", lambda: plan_with(
        keep("closed-configuration", lambda o: o["tool"] != "delete_variables")), lambda: [NOT_CONVERGING(None)]),
    "PLAN_OPERATION_TARGET": ("baseline", lambda: plan_with(set_op("closed-configuration", "set_variables", "serviceId", "x"))),
    "PLAN_OPERATION_UNKNOWN": ("baseline", lambda: plan_with(lambda f: ops(f, "closed-configuration")[0].update(tool="x"))),
    "PLAN_PHASE": ("baseline", lambda: plan_with(lambda f: f["phases"].append(
        next(p for p in f["phases"] if p["name"] == "closed-configuration")))),
    "REPOINT_SOURCE:*": (REPOINT, lambda: plan_with(set_op(REPOINT, "connect_service_source", "branch", "main"))),
    "ADOPT_INCOMPLETE:*": ("new-resources", lambda: plan_with(set_op(REPOINT, "connect_service_source", "branch", "main")),
                           lambda: [patch.object(sr, "repoint_check", lambda ev, f, r, now: ("n", {"images": {
                               n: r["image_sha256"] for n, r in ev["services"].items()}})),
                                    patch.object(sr, "merge_commit_check", lambda *a: "n"),
                                    patch.object(sr, "production_readback", lambda *a, **k: ("", {}))]),
    "READBACK_NOT_PRODUCTION_*:*": ("merge", lambda: plan_with(set_op(REPOINT, "connect_service_source", "branch", "main")),
                                    lambda: [patch.object(sr, "repoint_check", lambda ev, f, r, now: ("n", {"images": {
                                        n: r["image_sha256"] for n, r in ev["services"].items()}}))]),
    "READBACK_LEDGER_NOT_OWNER_IMAGE": ("routing", lambda: plan_with(set_op(
        "ledger-switch", "connect_service_source", "image", "ghcr.io/x/ledger@sha256:" + "1" * 64))),
    "STAGED_SERVICES_NOT_FROZEN_PHASE": ("owner-limits", lambda: plan_with(
        lambda f: ops(f, "owner-limits").pop())),
    "SCHEDULE_READBACK": ("schedule-activation", lambda: plan_with(
        set_op("schedule-activation", "update_service", "cronSchedule", "0 12 * * *"))),
    "COMMISSION_LEDGER_URL_STILL_ON_COMPLIANCE": ("ledger-switch", lambda: plan_with(
        set_op("ledger-switch", "delete_variables", "names", ["PORT"]))),
    "CUSTODY_NOT_CONFIRMED:*": ("secret-provision", frozen_with, lambda: [patch.object(sr, "frozen_names", lambda f: {})]),
    # the plan's pins and the code it was frozen from
    "INPUT_DRIFT:*": ("decisions", lambda: plan_with(pinned("phase_templates.py", "0" * 64))),
    "INPUT_DRIFT:sitting_runner.py": ("decisions", lambda: plan_with(pinned("sitting_runner.py", "0" * 64))),
    "PLAN_INPUT_SET": ("decisions", lambda: plan_with(lambda f: f["input_sha256"].pop("phase_templates.py"))),
    "PLAN_REVIEWED_HEAD_NOT_PINNED": ("decisions", lambda: plan_with(lambda f: f.update(reviewed_head_commit=None)), (), {"git": None}),
    "LEDGER_OWNER_IMAGE_NOT_IN_PLAN": ("routing", frozen_with, lambda: [templates_with(
        set_op("ledger-switch", "connect_service_source", "image", "ghcr.io/x/ledger:latest"))]),
    "STAGED_STEP_UNKNOWN": ("owner-activation:ledger", frozen_with, lambda: [templates_with(lambda f: ops(f, "owner-activation").clear())]),
    "CONVERGE_VALUES_TARGET_HAS_SECRET": ("closed-configuration", frozen_with, lambda: [patch.object(
        sr.credential_plan, "REQUIRED", sr.credential_plan.REQUIRED | {("legal", "BACKUP_MEMBER")})]),
    "IMAGE_SOURCE_DRIFT": ("baseline", frozen_with, lambda: [patch.object(sr, "IMAGE_SOURCE_DIGEST", "0" * 64)]),
    "IMAGE_SOURCE_DRIFT:FILE_SET": ("baseline", frozen_with, lambda: [patch.object(sr, "IMAGE_SOURCE_COUNT", 1)]),
    "IMAGE_SOURCE_MISSING:*": ("baseline", frozen_with, lambda: [patch.object(sr, "IMAGE_SOURCE_DIRS", ("no/such/dir",))]),
    "DECISIONS_EMPTY": ("decisions", frozen_with, lambda: [patch.object(sr, "decisions_obj", lambda: ({}, []))]),
    "WRITER_PREFLIGHT": ("secret-provision", frozen_with, lambda: [patch.object(
        sr.provision_operator, "preflight", side_effect=sr.credential_plan.Refused("x"))]),
}


GIT_EARLY = ("MERGE_COMMIT_UNVERIFIABLE", "MERGE_LANE_EMPTY", "MERGE_ALREADY_ON_MAIN", "MAIN_MOVED_NOT_IN_REVIEWED_HEAD",
             "REVIEWED_HEAD_HAS_OTHER_CODE:*")

# What cannot be known before production-branch-repoint, by reason. The reasons are printed in the checklist (Round 18, "What
# the rehearsal cannot know"); a test pins that. '*' stands for a computed part of a code.
LATE = {
    "PRODUCTION: only production can show it after the step (what the operator reads back or copies)": """
        COMPLIANCE_RUNS_BEFORE_COMMISSIONING:WAIT_AND_EXPORT_AGAIN COMPLIANCE_HAS_NOT_ENDED_ITS_START:*:WAIT_AND_EXPORT_AGAIN COMPLIANCE_DID_NOT_STOP_AT_CONFIG_LOAD:*:LOOK_AT_ITS_LOG GUARD_HAS_FEWER_ROWS_THAN_COMPLIANCE_HAS_DEPLOYMENTS:*_OF_* GUARD_AND_EXPORT_DISAGREE:*:READ_BOTH_AGAIN GUARD_AND_EXPORT_DISAGREE:GUARD_OLDER_THAN_THE_DEPLOYMENT:READ_BOTH_AGAIN COMMISSION_DRIFT:* LEDGER_LOG_PATH_NOT_THE_PLANS IMAGES_BEFORE_NOT_RUNNING:*:*:TAKE_THE_ROW_OF_THE_DEPLOYMENT_THAT_RUNS IMAGE_DIGEST_OF_ANOTHER_SERVICE:*:*
        IMAGE_DIGEST_OF_ANOTHER_SERVICE:client-portal:* ID_IS_A_*_ID:deployment:* *_NOT_PLAN_TARGET *:* DEPLOYMENT_GONE:* NOT_DEPLOYED:* NOT_DEPLOYED:*:* NOT_DEPLOYED_SINCE:*:*
        SERVICE_NOT_RUNNING:*:*:REDEPLOY_AND_EXPORT_AGAIN SERVICE_NOT_RUNNING_YET:*:*:WAIT_AND_EXPORT_AGAIN IMAGE_DIGEST_OF_TWO_SERVICES:*:* END_STATE_NOT_THE_PLANS:* ALERT_RECEIPT_INVALID ALERT_RECEIPT_REUSED BINDING_NOT_INVENTORY:* BINDING_NOT_NEW_RESOURCES
        BINDING_NOT_RUN_TARGET CAPACITY_* CAPACITY_PORTAL_HEALTH_ADDRESS PORTAL_DOMAIN_IS_NOT_WHERE_ITS_HEALTH_WAS_READ COMMISSION_LEDGER_URL_NOT_STAGED
        COMMISSION_LOG_DIGEST_IS_ANOTHER_VALUE_OF_THIS_RUN:COPY_IT_FROM_THE_OUTPUT_OF_THE_ONE_SHOT
        COMMISSION_NOT_CLOSED COMMISSION_RESTART_PROOF COMMISSION_STAGED_MISMATCH COMMISSION_START_COMMAND_NOT_RESTORED
        COMMISSION_START_COMMAND_NOT_STAGED COMPLIANCE_LEGAL_TOKENS_ABSENT COMPLIANCE_IS_STILL_STARTING:WAIT_AND_READ_THE_GUARD_AGAIN COMPLIANCE_STARTED_PAST_CONFIG_LOAD
        SUPERVISOR_LOG_SERVICES SUPERVISOR_LOG_ROW:* SUPERVISOR_LOG_LINE:* SUPERVISOR_LOG_OF_ANOTHER:* SUPERVISOR_LOG_OF_ANOTHER_DEPLOYMENT:* SUPERVISOR_LOG_ORDER:* SUPERVISOR_LOG_TIME:* THE_OBSERVER_TOLD_A_TROUBLE:* NO_BACKUP_CAN_BEGIN NO_MAIL_SINCE_ITS_LAST_START OBSERVER_VOLUME_KEEPS_ANOTHER_FIRST_DUE THE_LAST_MAIL_DID_NOT_REACH_YOU OBSERVER_LOG_OLDER_THAN_THE_EXPORT COORDINATOR_LOG_NOT_SHOWN COORDINATOR_LOG_NOT_READ_LAST THE_TRIGGER_MAY_STILL_ASK SUPERVISOR_DID_NOT_START:* OWNER_NOT_CLOSED_AND_NEW:* OWNER_NOT_OPEN:* COORDINATOR_NOT_OPEN COORDINATOR_DOES_NOT_ANSWER
        OBSERVER_NOT_ARMED OBSERVER_CANNOT_TELL OBSERVER_ARMED_FOR_ANOTHER_DUE TEST_ALERT_NOT_ACCEPTED ALERT_RECEIPT_NOT_OF_THE_TEST_ALERT
        CONVERGE_STAGED_MISSING:* CRASH_DEPLOYMENT_ALREADY_RECORDED CRASH_EMAIL_NOT_PROVEN
        CRASH_TARGET_NOT_APPROVED FIRST_DUE_INVALID INVENTORY_* LEDGER_LOG_PATH_NOT_ON_VOLUME LEDGER_SETTINGS_CHANGED
        LEDGER_VARIABLES_CHANGED LEDGER_VOLUME_CHANGED OWNER_NOT_HEALTHY RAILWAY_CONFIG_APPLY_USED
        READBACK_DEPLOYMENT_IDS_NOT_DISTINCT READBACK_ID_OF_OTHER_SERVICE:*:* READBACK_IMAGE_NOT_REPOINT_IMAGE:*
        READBACK_REPLAYED:*:* DEPLOYMENT_CREATED_AT_CHANGED:* DEPLOYMENT_CREATED_AFTER_READBACK:* DEPLOYMENT_NOT_AFTER_BEGIN:*
        DEPLOYMENT_NOT_THE_ONE_SEEN_LAST:* DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:* COMMISSION_GUARD_COMPLIANCE_NAMES ID_IS_A_*_ID:*:* REPOINT_COMMIT:* REPOINT_IMAGE_CHANGED:* REPOINT_STAGED_MISMATCH SECRET_COMMIT_*
        SECRET_COMMIT_LIVE_NAMES:*:* SECRET_COMMIT_NAMES_NOT_BEGIN_EXPORT SECRET_COMMIT_NAMES_NOT_WRITER_STATE
        SECRET_COMMIT_SERVICES_NOT_WRITER_STATE SEO_KILL_SWITCH_NOT_ENGAGED STAGED_MISMATCH WRITER_NOT_COMPLETE WRITER_NOT_COMPLETE:*_OF_*_WRITES
        WRITER_NAME_NOT_IN_THE_CREDENTIAL_PLAN:*
        WRITER_STATE_CHANGED WRITER_STATE_NO_NAMES WRITER_STATE_SCHEMA WRITER_STATE_TOO_MANY_NAMES""",
    "PEOPLE: the merge as it will really be made, and every statement of the operator": """
        MERGE_COMMIT_CHANGED_NOTHING:GIVE_THE_COMMIT_THAT_BROUGHT_THE_LANE
        MERGE_COMMIT_IS_REVIEWED_HEAD MERGE_COMMIT_NOT_AFTER_BASE MERGE_COMMIT_NOT_ON_MAIN MERGE_COMMIT_NOT_THE_MERGE
        MERGE_DOES_NOT_CONTAIN_REVIEWED_HEAD MERGE_DONE_BEFORE_REPOINT MERGE_REVERTED_ON_MAIN
        MERGE_SECOND_PARENT_NOT_REVIEWED_HEAD MERGE_REVIEWED_HEAD_NOT_PLAN ATTESTATION_CHECKS_NOT_STEP
        ATTESTATION_INCOMPLETE DECISIONS_NOT_CONFIRMED DEPLOYMENT_STATUS_IS_NOT_PROOF CONVERGED_SAME_AS_BEGIN""",
    "CLOCK: when a readback is taken and how long people take": """
        CLOCK_IS_BEHIND_THE_LAST_RECORD:IF_THE_NETWORK_SAYS_THE_SAME_TIME_WAIT_AND_NEVER_SET_IT CLOCK_IS_BEHIND_THE_LAST_RECORD:WAIT_*_SECONDS_AND_TRY_AGAIN
        CRASH_AFTER_THE_READBACK:WAIT_AND_READ_THE_SAME_CRASH_AGAIN BEFORE_WAS_MADE_AFTER_THE_BEGIN:*
        *_NOT_FRESH *_NOT_AFTER_BEGIN *_NOT_AFTER_LAST_RECORD CONVERGED_VALUES_NOT_AFTER_BEGIN CRASH_NOT_AFTER_BEGIN
        COMMITTED_AT_NOT_AFTER_THE_BEGIN COMMITTED_AT_AFTER_THE_READBACK DEPLOYMENT_NOT_AFTER_THE_COMMIT:*""",
    "FORM: a mistake in the operator's file: a plain refusal, corrected and given again": """
        IMAGES_BEFORE_COMMIT:* IMAGES_BEFORE_SCHEMA IMAGES_BEFORE_SERVICE_SET IMAGE_DIGEST:* *_* CAPACITY_END_STATE_EXPORT_REQUIRED *_BAD_CHARACTER *_MALFORMED *_NON_FINITE_NUMBER *_NOT_AN_OBJECT *_NOT_A_REGULAR_FILE *_NOT_UTF8 *_SCHEMA
        *_TOO_LARGE *_TOO_MANY_VALUES *_UNREADABLE *_CAPTURED_AT_INVALID BINDING_INVALID CAPACITY_MEASURED_AT_NOT_CANONICAL
        CAPACITY_SCHEMA COMMISSION_SCHEMA CONVERGE_VALUES_SCHEMA CRASH_DEPLOYMENT_ID CRASH_SCHEMA EVIDENCE_KEY_COLLISION
        EVIDENCE_TIMESTAMP_INVALID EVIDENCE_TIMESTAMP_NOT_CANONICAL JSON_TOO_DEEP LEDGER_SCHEMA READBACK_DEPLOYMENT_ID:*
        READBACK_SCHEMA READBACK_SCHEMA:* COMMITTED_AT_REQUIRED COMMITTED_AT_IS_THE_TIME_OF_A_DEPLOYMENT:* SECRET_COMMIT_STAGED_OVER_LIVE:* OWN_START_COMMANDS_NOT_SHOWN OWN_START_COMMANDS_SCHEMA START_COMMAND_OF_ANOTHER_DEPLOYMENT:* START_COMMAND_NOT_THE_PLANS:* TRIGGER_NOT_DEPLOYED_AFTER_THE_READBACK TRIGGER_RUNS_SCHEMA READBACK_DEPLOYMENT_ID:backup-trigger DEPLOYMENT_CREATED_AT_INVALID:backup-trigger COMMISSION_COMPLIANCE_ENDED_ELSEWHERE COMMISSION_NOTHING_DEPLOYED_AFTER_THE_ONE_SHOT COMMISSION_ONE_SHOT_WOULD_RUN_AGAIN READBACK_DEPLOYMENT_ID:compliance DEPLOYMENT_CREATED_AT_INVALID:compliance THE_GUARD_SAYS_WHAT_MUST_NOT_BE:NOTHING_BEGUN_NOTHING_ENDED COMMITTED_AT_NOT_READ COMMITTED_AT_NEEDS_THE_SECONDS COMMITTED_AT_SERVICES READBACK_SERVICE_SET REPOINT_SCHEMA REPOINT_SCHEMA:* REPOINT_SERVICE_SET
        DEPLOYMENT_STATUS_NOT_KNOWN:*:*:ASK_THE_COORDINATOR DEPLOYMENT_CREATED_AT_INVALID:* READBACK_CAPTURED_AT_INVALID SECRET_COMMIT_LIVE_NAMES_SERVICES SECRET_COMMIT_SCHEMA STAGED_SCHEMA""",
    "GUARD FILE: the Compliance guard file has a wrong shape, or is the guard of the other step: a plain refusal, corrected and given again (round 22, Q-b)": """
        GUARD_EVIDENCE_MALFORMED:NOTHING_BEGUN_CORRECT_THE_FILE_AND_GIVE_IT_AGAIN THIS_IS_THE_GUARD_OF_*:NOTHING_BEGUN_GIVE_THE_GUARD_OF_THIS_STEP
        EVIDENCE_NOT_UTF8 EVIDENCE_MAY_CONTAIN_SECRET GUARD_DOUBT_NOT_READ:GIVE_THE_SAME_COMMAND_AGAIN GUARD_OLDER_THAN_A_DOUBT:READ_THE_GUARD_AGAIN GUARD_OLDER_THAN_A_DOUBT:THE_CLOCK_WAS_AHEAD CLOCK_WAS_AHEAD:NOT_WRITTEN_DOWN:CONTACT_THE_COORDINATOR THE_CLOCK_JUMPED_TOO_OFTEN GUARD_OLDER_THAN_A_DOUBT:NOT_KNOWN_WHICH_CAME_FIRST HAND_DEPLOYMENT:NOT_RULED_OUT:CALL_THE_COORDINATOR NO_NUMBER_IS_LEFT
        THE_GUARD_SAYS_WHAT_MUST_NOT_BE:THE_DOUBT_COULD_NOT_BE_RECORDED:* TOO_MANY_FILES_THAT_COULD_NOT_BE_JUDGED""",
    "BEFORE: refused by the read-only baseline step, or by every command that loads the run or the plan": """
        BASELINE_DEPLOY_DRIFT:* BASELINE_DRIFT:* BASELINE_DRIFT_FIELDS:* BASELINE_NOT_FRESH BASELINE_SCHEMA
        BASELINE_SERVICE_ID_DRIFT:* BASELINE_SOURCE_DRIFT:* BASELINE_TARGET_NOT_FROZEN BASELINE_TCP_PROXY_DRIFT:*
        BASELINE_VOLUME_ATTACHMENT_DRIFT BASELINE_VOLUME_ID_DRIFT IMAGE_SOURCE_DRIFT:* IMAGE_SOURCE_DRIFT:EMPTY_DIR
        IMAGE_SOURCE_DRIFT:PYCACHE IMAGE_SOURCE_DRIFT:SYMLINKED_DIR CHAIN_BROKEN CHAIN_GAP CHAIN_HEAD_INVALID
        CHAIN_HEAD_MISMATCH CODE_FILE_MISSING: CODE_FILE_MISSING:* CODE_LIST_INVALID CODE_UNLISTED:*
        EVIDENCE_REUSED_IN_CHAIN KEYSTORE_UNAVAILABLE MANIFEST_HMAC_INVALID MANIFEST_SCHEMA PLAN_TARGET RECORD_HMAC_INVALID
        RECORD_NOT_BOUND_TO_RUN RECORD_SCHEMA RECORD_TOO_LARGE RECORD_TRANSITION RUN_DIR_ANCHOR_MISMATCH RUN_DIR_MISSING RUN_DIR_MISSING:AND_THE_KEY_STORE_GAVE_NO_ANSWER RUN_DIR_NAME_CANNOT_BE_READ_AGAIN RUN_DIR_UNREADABLE:GIVE_THE_SAME_COMMAND_AGAIN INIT_HALF_DONE_USE_A_NEW_RUN_DIRECTORY RUN_DIR_NOT_EMPTY
        THIS_STEP_WAS_STARTED_BEFORE:PRODUCTION_SHOWS_IT:* COMPLIANCE_RUNS_AND_ITS_LOG_ENDS:ONE_OF_THE_TWO_IS_WRONG CLOSE_EXPORT_REQUIRED CLOSE_EXPORT_STEP_NOT_BEGUN THE_EXPORT_SHOWS_NO_CRASH:*:* THE_EXPORT_SHOWS_ANOTHER_DEPLOYMENT:* EXPORT_OLDER_THAN_A_DOUBT:READ_PRODUCTION_AGAIN FILE_OLDER_THAN_A_FINDING:READ_PRODUCTION_AGAIN DEPLOYMENT_TIME_BEFORE_A_LOOK_THAT_DID_NOT_SHOW_IT:* THE_EXPORT_SAYS_WHAT_MUST_NOT_BE:NOTHING_ENDED TOO_LITTLE_ROOM_ON_THE_DISK ONE_TIME_STEP_BEGUN_IN_ANOTHER_DIRECTORY ONE_TIME_STEP_NOT_KNOWN_FROM_ANOTHER_DIRECTORY WRITER_NAMES_THAT_WERE_THERE_BEFORE:* WRITER_STATE_NOT_ON_DISK:*:TRY_AGAIN MANIFEST_MISSING RECORD_MISSING WRITER_STATE_MISSING ONE_TIME_LATCH_LOST:* ONE_TIME_STEP_WAS_BEGUN_ITS_RECORD_IS_GONE:* RUN_DIR_ANCHOR_INVALID KEYSTORE_ITEM_MISSING PLAN_UNREADABLE *:NOTHING_WAS_WRITTEN THIS_PYTHON_CANNOT_WORK_INSIDE_AN_OPEN_DIRECTORY
        RUN_DIR_UNEXPECTED_ENTRY RUN_DIR_NOT_BOUND_TO_MANIFEST:THIS_IS_NOT_THE_RUNS_OWN_DIRECTORY_CALL_THE_COORDINATOR""",
    "ORDER: records of this run that every begin and close writes; the rehearsal writes them in the same order": """
        IMAGES_BEFORE_NOT_RECORDED COMMITTED_AT_NOT_RECORDED:* *_STEP_NOT_BEGUN CAPACITY_STEP_NOT_BEGUN ADOPT_STEP_NOT_BEGUN CONVERGE_ROLES_NOT_RECORDED CONVERGE_STEP_NOT_BEGUN CRASH_STEP_NOT_BEGUN
        EXPECTED_STEP FIRST_DUE_NOT_RECORDED MERGE_MAIN_TIP_NOT_RECORDED MERGE_REVIEWED_HEAD_NOT_PINNED PREVIOUS_STEP_NOT_PASS
        READBACK_STEP_NOT_BEGUN REPOINT_IMAGES_NOT_RECORDED WRITER_PLANNED_WRITES_NOT_RECORDED STAGED_STEP_REQUIRED STEP_ALREADY_BEGUN_NO_RETRY
        UNKNOWN_EVIDENCE_KIND WRITER_STATE_NOT_RECORDED ATTESTATION_STEP_UNKNOWN""",
    "ADMISSION: the separate admission run, after sitting 1": """
        ADMISSION_BLOCKED_BY_DECISIONS:* ADMISSION_RUN_ID_NOT_THIS_RUN ADMISSION_RUN_ID_REQUIRED
        PLAN_REVIEWED_HEAD_NOT_FOR_ADMISSION ADMISSION_NOT_IN_SITTING1:USE_AN_ADMISSION_RUN ADMISSION_RUN_INIT_REQUIRED
        STEP_NOT_IN_ADMISSION_RUN ADMISSION_UNNAMED_CHANGE:*:*:* SITTING1_CHANGED SITTING1_END_STATE_NOT_RECORDED SITTING1_LOCKED
        SITTING1_LOCKED:*_LEFT_OPEN:RETRY_WITH_CLOSE_PASS SITTING1_NOT_FOUND:* SITTING1_* SITTING1_NOT_A_SITTING_RUN
        SITTING1_NOT_COMPLETE SITTING1_REQUIRED SITTING1_STOPPED SITTING1_STOPPED* SITTING1_STOPPED:NOT_FOR_EVERY_RUN* SITTING1_TARGET_MISMATCH SITTING1_UNREADABLE
        RUN_DIR_MODE_0700 RUN_DIR_MUST_BE_PRIVATE RUN_DIR_IS_THE_RUNNERS_OWN PREPARED_BYTES_LEFT_NO_GO""",
    # Round 19 (class F): the walk starts at begin and close themselves, so also what a command refuses before and around the checks.
    "LOAD: what every command checks when it loads the run, the plan, the code, the key store and the evidence registry": """
        CODE_DRIFT:* CODE_DRIFT:MANIFEST_FILE_SET CODE_DRIFT:sitting_runner.py DECISIONS_CHANGED EVIDENCE_REGISTRY EVIDENCE_REGISTRY_ANCHOR_INVALID
        EVIDENCE_REGISTRY_BROKEN EVIDENCE_REGISTRY_BUSY EVIDENCE_REGISTRY_CONFLICT EVIDENCE_REGISTRY_ENTRY:CHANGE_NOTHING_THERE_CALL_THE_COORDINATOR EVIDENCE_REGISTRY_MISSING
        EVIDENCE_REGISTRY_UNANCHORED FROZEN_PLAN ONE_TIME_LATCH_HELD_BY_ANOTHER_RUN:* PLAN_CHANGED PLAN_KIND_NOT_RUN_KIND
        PLAN_NOT_BOUND_TO_RUN PLAN_TARGET_NOT_BOUND_TO_RUN RECORD_EXISTS RUN_ALREADY_INITIALISED RUN_DIR_ANCHORED RUN_KIND
        EVIDENCE_REGISTRY_UNREADABLE:* EVIDENCE_REGISTRY_UNREADABLE:MARKER RUN_STATE_UNREADABLE:* RUN_STATE_UNREADABLE:FILE RUN_DIR_UNREADABLE:* STOP_FILE_UNREADABLE:NOT_KNOWN_WHETHER_STOPPED_TRY_AGAIN
        KEYSTORE_READ_FAILED WRITER_STATE_UNREADABLE
        CAUSE_WITHOUT_A_ROW INIT_HALF_DONE_USE_A_NEW_RUN_DIRECTORY:* RUN_LOCKED RUN_NOT_INITIALISED WRITER_CODE_DRIFT:*""",
    "COMMAND: how the command was typed: an option missing or too many, another file, a wrong confirmation: plain refusals": """
        EVIDENCE_HAS_A_BYTE_ORDER_MARK:SAVE_IT_WITHOUT_ONE THIS_IS_A_FILE_OF_THE_RUNNER
        BINDING_MUST_BE_PRIVATE BINDING_REQUIRED BINDING_SHA_MISSING EVIDENCE_REQUIRED INTERRUPTED_NOTHING_BEGUN NOT_APPROVED REPLACEMENT_NOT_CONFIRMED:*
        PRE_EVIDENCE_REQUIRED RESULT *_REQUIRED STEP_NOT_IN_RUN_KIND STEP_NOT_OPEN STEP_TAKES_NO_EVIDENCE
        STEP_TAKES_NO_PRE_EVIDENCE STEP_TAKES_NO_PRODUCTION_EXPORT TERMINAL_REQUIRED TERMINAL_UNAVAILABLE:* CANNOT_PRINT:* UNKNOWN_STEP EVIDENCE_ALREADY_USED
        EVIDENCE_CHANGED_AT_CONFIRMATION EVIDENCE_MALFORMED:*
        THE_EXPORT_FILE_IS_GUARD_EVIDENCE:NOTHING_BEGUN_GIVE_THE_EXPORT_WITH_--production-export
        THE_GUARD_FILE_IS_NOT_GUARD_EVIDENCE:NOTHING_BEGUN_GIVE_THE_GUARD_WITH_--evidence""",
    "WRITER: what only the running writer program can show": """
        CHAIN_HEAD_MOVED_BEFORE_WRITER INVENTORY_EXPIRED_AT_READY WRITER_NOT_RELEASED WRITER_PREFLIGHT_NOTHING_BEGUN:*
        WRITER_READY_INVALID WRITER_STATE_ALREADY_PRESENT WRITER_STATE_WITHOUT_LATCH_RUN_STOPPED WRITER_TIMEOUT""",
    "STOPPED: the run is stopped, or an error in the middle of a step stops it": """
        RECORD_LINK_ERROR_RUN_STOPPED:* RUN_STOPPED RUN_STOPPED_DURING_RECORD
        RUN_STOPPED* RUN_STOPPED:USE_A_NEW_RUN_DIRECTORY* STEP_FAILED_STOPPED:*:* STEP_FAILED_STOPPED:*:*:*
        STEP_FAILED_STOPPED:*:Interrupted STEP_FAILED_STOPPED:*:STOP_NOT_LATCHED*
        STOP_NOT_ANCHORED:* STOP_NOT_ANCHORED:RUN_STOP_COMMAND_FIRST""",
    "REHEARSAL: the rehearsal's own answers": """
        NOT_READY:*:* NOT_READY:*:REHEARSAL_FAILED:* NOT_READY:merge:* NOT_READY:production-branch-repoint:BASELINE_TOO_OLD_FOR_THE_STEPS_AHEAD
        NOT_READY:secret-provision:WRITER_STATE_ALREADY_PRESENT REHEARSAL_IS_FOR_A_SITTING""",
}


class Codes:
    """The refusal codes the checks of a later step can reach, walked from the source: every need(..., code) and
    Refused(code) of every function called, directly or not, from ROOTS. A computed part of a code is '*'."""
    ROOTS = ("step_ready", "onetime_free", "verify_facts", "binding_check", "six_hour_rule", "open_blockers", "converge_begin",
             "converge_roles", "merge_commit_check", "_begin", "_close", "_close_locked", "Command.__enter__", "Command.__exit__")
    METHODS = True  # follow x.append(...) to Run.append, also where x is a plain list (then too much is walked, never too little)
    GIT = ("LocalGit", "PlannedMerge")

    def __init__(self, tree):
        self.functions, self.constants = {}, {}
        for n in tree.body:
            if isinstance(n, ast.FunctionDef):
                self.functions[n.name] = n
            elif isinstance(n, ast.ClassDef):
                self.functions.update({n.name + "." + m.name: m for m in n.body if isinstance(m, ast.FunctionDef)})
            elif isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant) and type(n.value.value) is str:
                self.constants[getattr(n.targets[0], "id", "")] = n.value.value

    def text(self, e):
        """The code an expression gives. Round 19: a computed part, however it is written (+, %, an f-string), is '*'; an expression
        with no literal part at all (a code made elsewhere) is the bare '*', and those are counted per function."""
        if isinstance(e, ast.JoinedStr):
            return [re.sub(r"\*+", "*", "".join(v.value if isinstance(v, ast.Constant) else "*" for v in e.values))]
        if isinstance(e, ast.BinOp) and isinstance(e.op, ast.Mod):
            return [re.sub("%[sd]", "*", x) for x in self.text(e.left)]
        if isinstance(e, ast.Constant):
            return [str(e.value)]
        if isinstance(e, ast.BinOp):
            return [re.sub(r"\*+", "*", a + b) for a in self.text(e.left) for b in self.text(e.right)]
        if isinstance(e, ast.IfExp):
            return self.text(e.body) + self.text(e.orelse)
        return [self.constants.get(getattr(e, "id", None), "*")]

    def reached(self):
        seen, todo = set(), list(self.ROOTS)
        while todo:
            f = todo.pop()
            if f in seen or f not in self.functions:
                continue
            seen.add(f)
            called = [n.func for n in ast.walk(self.functions[f]) if isinstance(n, ast.Call)]
            todo += [n.id for n in called if isinstance(n, ast.Name)]
            # round 19: methods too: of the run and the context managers by name (a class called is entered)
            todo += [k for n in called for k in self.functions if (self.METHODS and isinstance(n, ast.Attribute) and k == "Run." + n.attr)
                     or (isinstance(n, ast.Name) and k in (n.id + ".__init__", n.id + ".__enter__", n.id + ".__exit__"))]
            if f == "merge_commit_check":
                todo += [k for k in self.functions if k.split(".")[0] in self.GIT]
        return seen

    def codes(self):
        out = {}
        for f in self.reached():
            for n in ast.walk(self.functions[f]):
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("need", "Refused", "refused_with", "commit_refused"):
                    for a in n.args[1:2] if n.func.id == "need" else n.args[:1]:
                        for c in self.text(a):
                            out.setdefault(c, collections.Counter())[f] += 1
        # A bare '*' passes on a code that another module (freeze_plan's export rules) or the caller made.
        self.relays = dict(out.pop("*", {}))
        return out


RELAYS = {"_verify_kind": 2, "export_for": 1, "within_six_hours": 1, "sitting1_held.__enter__": 1, "Command.__exit__": 1, "decisions_obj": 1, "run_tool": 3, "the_command_line_fits": 1, "stop_seen": 1,
          "baseline_check": 1, "secret_scan": 3, "Command.__enter__": 1, "name_list": 1, "guard_doubt": 1, "guard_in_form": 2, "unjudged": 1, "refused_with": 1, "commit_refused": 1, "for_each": 1, "all_damage": 1, "need": 2,
          "state_read": 1, "confirm_decisions": 1, "open_run": 2, "registry_told": 1, "step_in_time": 1}


# Round 20 (coordinator's review): a code whose end is computed could hide a new one. Each, with every place that makes it (one more
# place fails) and the test that lists what can fill it.
OPEN_ENDED = {
    "*_*": ({"strict_json": 1}, "the two refusals of the parser itself: DUPLICATE_KEY and NON_FINITE_NUMBER (test_the_parsers_own_refusals)"),
    "SITTING1_*": ({"sitting1_held.__enter__": 1}, "a refusal of loading sitting 1: every one is walked (round19_stop.test_every_refusal_of_the_state_is_a_refusal_only)"),
    "CAPACITY_*": ({"_verify_kind": 2}, "capacity_report's own refusals (behaviour_cases capacity|..., capacity holds|...)"),
    "INVENTORY_*": ({"binding_check": 1}, "freeze_plan.check_baseline's refusals: the export rows (export_rows.py)"),
    "SECRET_COMMIT_*": ({"export_for": 1}, "STAGED_INCOMPLETE:<service> of the same check"),
    "*:*": ({"proven_export": 1}, "the comparison's labels: FIELD_SPECS lists every one")}


class Rehearsed(unittest.TestCase):
    maxDiff = None

    def test_the_parsers_own_refusals(self):
        self.assertEqual([refused(sr.strict_json, x, "X") for x in (b'{"a": 1, "a": 2}', b'{"a": NaN}')], ["X_DUPLICATE_KEY", "X_NON_FINITE_NUMBER"])
        tree = ast.parse((GATE5 / "sitting_runner.py").read_text())
        inner = {n.args[-1].value for f in tree.body if isinstance(f, ast.FunctionDef) and f.name in ("_no_dupes", "_no_constants")
                 for n in ast.walk(f) if isinstance(n, ast.Call) and getattr(n.func, "id", "") in ("need", "Refused")}
        self.assertEqual(inner, {"DUPLICATE_KEY", "NON_FINITE_NUMBER"})

    def test_a_code_with_an_open_end_comes_from_its_place_only(self):
        got = Codes(ast.parse((GATE5 / "sitting_runner.py").read_text())).codes()
        self.assertEqual({c: dict(n) for c, n in got.items() if re.fullmatch(r"\*[_:]\*|[A-Z0-9_]+_\*", c)}, {c: n for c, (n, _) in OPEN_ENDED.items()})

    def setUp(self):
        for p in rs.merge_patches():
            p.start()
            self.addCleanup(p.stop)

    def test_a_good_plan_is_ready(self):
        with rs.before_the_merge():
            frozen = frozen_with()
            run = sr.rehearse(frozen, git=sr.PlannedMerge(rs.reviewed_head()))
        self.assertEqual([r["step"] for r in run.chain if r["status"] == "PASS"], SITTING)
        self.assertEqual(sorted(sr.chain_facts(run.chain, "secret-provision")["completed_names"]), sorted(O.REHEARSED_WRITES))

    def test_the_clock_and_the_order_of_the_records(self):
        now = dt.datetime(2026, 12, 23, 18, tzinfo=U)
        timed, real = [], sr.six_hour_rule
        with rs.before_the_merge(), patch.object(sr, "six_hour_rule", lambda run, n, at: timed.append(n) or real(run, n, at)):
            run = sr.rehearse(frozen_with(), git=sr.PlannedMerge(rs.reviewed_head()), now=now)
        at = [dt.datetime.fromisoformat(r["at"]) for r in run.chain]
        self.assertEqual(at, sorted(at))
        self.assertLess(now, at[0])
        self.assertLess(at[-1], now + dt.timedelta(hours=2, minutes=40))  # a rehearsal is short: it does not foretell durations (round 30: 16 exports more, a minute each; round 31: the logs, and 13 minutes for the trigger)
        self.assertEqual(timed.count("closed-configuration"), 2)  # begin and close
        begun = sr.chain_record(run.chain, "secret-commit", "UNKNOWN")["facts"]
        self.assertEqual(begun["staged_writer_names"], [])
        self.assertEqual(len(begun["evidence_parts"]), 1)

    def test_other_shapes_of_production_that_are_fine(self):
        """A credential only a caller map holds; the writer's names partly there; the copies there and the source not."""
        for change, want in (
                (name("seo", drop=["SEO_FINANCE_CALLER_TOKEN"]), None), (name("finance", "SOMETHING_ELSE"), None),
                (name("legal", "LEGAL_COMPLIANCE_TOKEN", "BACKUP_COORD_TOKEN"), None),
                (name("compliance", "COMPLIANCE_LEGAL_CALLER_TOKEN"), "NOT_READY:ledger-switch:LEDGER_SWITCH_COMPLIANCE_NAMES")):
            with rs.before_the_merge():
                self.assertEqual(refused(sr.rehearse, frozen_with(change), git=sr.PlannedMerge(rs.reviewed_head())), want)

    def test_an_operation_or_a_kind_it_does_not_know_is_never_ready(self):
        self.assertEqual(refused(sr.rehearse, plan_with(lambda f: ops(f, "owner-limits")[0].update(tool="x"))),
                         "NOT_READY:owner-limits:PLAN_OPERATION_UNKNOWN")
        for step, key in (("merge", "pre"), ("portal", "evidence")):
            with patch.dict(sr.BY_NAME, {step: {**sr.BY_NAME[step], key: "new-kind"}}):
                self.assertEqual(refused(sr.rehearse, frozen_with()), "NOT_READY:" + step + ":REHEARSAL_HAS_NO_EVIDENCE")
        self.assertEqual(refused(sr.rehearse, {"kind": "admission"}), "REHEARSAL_IS_FOR_A_SITTING")
        directory = sr.RehearsedDirectory()
        self.assertEqual(refused(sr.writer_state_check, directory), "WRITER_NOT_COMPLETE")

    def test_every_early_code_is_refused(self):
        for code, (step, build, *more) in EARLY.items():
            patches = more[0] if more else ()
            kw = more[1] if len(more) > 1 else {}
            with self.subTest(code), rs.before_the_merge(), contextlib.ExitStack() as stack:
                frozen = build()
                git = sr.PlannedMerge(rs.reviewed_head())
                for p in patches() if callable(patches) else ():
                    stack.enter_context(p)
                got = refused(sr.rehearse, frozen, **{"git": git, **kw}) or "READY"
                want = "NOT_READY:" + step + ":" + code
                parts = want.split("*")
                self.assertTrue(got.startswith(parts[0]) and all(x in got for x in parts), (want, got[:300]))

    def test_every_reachable_code_is_early_or_on_the_list(self):
        walk = Codes(ast.parse((GATE5 / "sitting_runner.py").read_text()))
        found = set(walk.codes())
        late = [c for block in LATE.values() for c in block.split()]
        self.assertEqual(len(late), len(set(late)))
        early = set(EARLY) - {
            "WRITER_PREFLIGHT", "ADOPT_INCOMPLETE:*",
            "BASELINE_STALE:STOP_AND_CONTACT_THE_COORDINATOR_NO_FRESH_RUN_RECOVERY"} | set(GIT_EARLY)  # these reach need() as an argument (RELAYS)
        self.assertEqual(early & set(late), set())
        self.assertEqual(found - early - set(late), set(), "a new refusal code: rehearse it, or say why it cannot be known early")
        self.assertEqual((early | set(late)) - found, set())
        self.assertGreater(len(found), 300)
        # the functions that only pass a code on: freeze_plan's own export rules held for the frozen baseline already
        # (round 19: with how many places in each, so that one more in the same function is noticed)
        self.assertEqual(walk.relays, RELAYS)

    def test_a_new_code_is_noticed_however_it_is_written(self):
        """Mutants of the source: a refusal added to a check, with a literal, concatenated, %-formatted, f-string or variable code."""
        source = (GATE5 / "sitting_runner.py").read_text()
        for where in ("def _verify_kind(kind, ev, d, frozen, step, ctx, evidence_sha, now):\n",
                      "def _close_locked(run, frozen, name, result, evidence, confirmed, reason=None, typed=None, export=None):\n",
                      "    def _append(self, name, status, evidence_sha, note, facts):\n"):
            self.assertEqual(source.count(where), 1)
            for code in ("'NEW_CODE'", "'NEW_CODE:' + str(ev)", "'NEW_CODE:%s' % ev", "f'NEW_CODE:{ev}'", "f'{ev}:NEW_CODE'", "code_of(ev)", "f'{ev}'"):
                deep = where.startswith("    ")
                walk = Codes(ast.parse(source.replace(where, where + ("    " if deep else "") + "    need(False, " + code + ")\n")))
                new = [c for c in walk.codes() if "NEW_CODE" in c]
                self.assertTrue(new or walk.relays != RELAYS, (where, code))

    def test_the_checklist_lists_the_reasons(self):
        doc = (REPO / "docs/deploy/gate5-sitting-checklist.md").read_text()
        part = " ".join(doc.partition("What the rehearsal cannot know")[2].split())
        for reason in LATE:
            self.assertIn(reason, part)

    def test_git_as_it_is(self):
        repo, base, reviewed, squash, tip = rs.merge_fixture()

        def git(*a):
            return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, check=True, env={
                "PATH": os.environ["PATH"], "HOME": str(repo), "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}).stdout.strip()
        self.assertEqual(refused(sr.PlannedMerge, reviewed), "MERGE_ALREADY_ON_MAIN")
        true_merge = git("commit-tree", reviewed + "^{tree}", "-p", base, "-p", reviewed, "-m", "true merge")
        moved = git("commit-tree", squash + "^{tree}", "-p", base, "-m", "x")
        other = git("commit-tree", git("rev-parse", base + "^{tree}"), "-p", base, "-m", "another PR, same files")
        reverted = git("commit-tree", base + "^{tree}", "-p", true_merge, "-m", "a revert of the merge")
        for at, code in ((base, None), (true_merge, "MERGE_ALREADY_ON_MAIN"), (moved, "MERGE_ALREADY_ON_MAIN"),
                         (other, "MAIN_MOVED_NOT_IN_REVIEWED_HEAD"), (reverted, "MERGE_ALREADY_ON_MAIN")):
            git("update-ref", "refs/heads/probe", at)
            with self.subTest(at=at), patch.object(sr, "MAIN_REF", "refs/heads/probe"):
                self.assertEqual(refused(sr.PlannedMerge, reviewed), code)
        with rs.before_the_merge():
            self.assertEqual(refused(sr.PlannedMerge, base), "MERGE_LANE_EMPTY")
            self.assertEqual(refused(sr.PlannedMerge, "0" * 40), "MERGE_COMMIT_UNVERIFIABLE")
            planned = sr.PlannedMerge(reviewed)
            self.assertIn("its tree is exactly", sr.merge_commit_check(K.sitting_runner.PLANNED_MERGE, reviewed, base, planned))
        # the real merge must be newer than main's tip at the repoint
        self.assertIsNone(refused(sr.merge_commit_check, squash, reviewed, base))
        for since in (squash, tip):
            self.assertEqual(refused(sr.merge_commit_check, squash, reviewed, since), "MERGE_DONE_BEFORE_REPOINT")

    def test_it_has_nothing_to_write_with(self):
        """No file is created or opened for writing, no key store is asked, no process but read-only git is started."""
        with rs.before_the_merge():
            frozen, git = frozen_with(), sr.PlannedMerge(rs.reviewed_head())
            real = os.open

            def read_only(path, flags, *a, **k):
                self.assertFalse(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT) and path != os.devnull, path)  # git's standard input is nothing (round 22)
                return real(path, flags, *a, **k)
            asked = []
            real_run = subprocess.run

            def run(args, **k):
                asked.append(args[3])
                return real_run(args, **k)
            with rs.disk(open=read_only), patch.object(sr, "keystore", side_effect=AssertionError("key store")), \
                    patch.object(sr.subprocess, "run", run), \
                    patch.object(sr, "confirm", side_effect=AssertionError("asked")):
                sr.rehearse(frozen, git=git)
        self.assertLessEqual(set(asked), {"cat-file", "rev-parse", "rev-list", "merge-base", "ls-tree", "diff"})


class TheRecordedTip(T.Base):
    def test_a_merge_needs_a_recorded_tip(self):
        ev = rs.merge_evidence(T.readback())
        for tip, code in ((None, "MERGE_MAIN_TIP_NOT_RECORDED"), (5, "MERGE_MAIN_TIP_NOT_RECORDED"), ("abc", "MERGE_MAIN_TIP_NOT_RECORDED"),
                          (rs.merge_fixture()[1] + "0", "MERGE_MAIN_TIP_NOT_RECORDED"), (rs.merge_fixture()[1], None)):
            for facts in ({"main_tip": tip}, *((None,) if tip is None else ())):
                begun = {"step": REPOINT, "status": "UNKNOWN", "facts": facts, "note": None, "evidence_sha256": None}
                run = type("R", (), {"chain": [begun], "d": None, "m": None})()
                with self.subTest(facts=facts), patch.object(sr, "production_readback", lambda *a: ("", {})), patch.object(sr, "shown_ids", lambda *a: []), \
                        patch.object(sr, "capture_gate", lambda *a: None):
                    self.assertEqual(refused(sr.verify, "production_readback", ev, None, self.frozen, step="merge", ctx=run), code)


class BeforeTheRepoint(r13.LiveBase):
    """The real begin of production-branch-repoint."""

    def begin(self, now=None):
        asked = []
        with patch.object(sr, "confirm", asked.append), rs.before_the_merge():
            return refused(self.call, "begin", REPOINT), len(asked)

    def with_production(self, change):
        original = copy.deepcopy(self.baseline)
        self.addCleanup(setattr, self, "baseline", original)
        self.baseline = rs.live_shape_export("sitting")[0]
        change(self.baseline)
        self.frozen = fp.freeze(json.dumps(self.baseline), rs.reviewed_head())
        self.plan.write_text(json.dumps(self.frozen))

    def test_it_refuses_what_the_rehearsal_refuses_before_anything_is_typed(self):
        for change, code in ((name("compliance", "COMPLIANCE_LEGAL_URL"), "secret-commit:COMPLIANCE_LEGAL_URL_PRESENT"),
                             (name("compliance", "COMPLIANCE_SERVICE_TOKEN"), "ledger-switch:LEDGER_SWITCH_COMPLIANCE_NAMES"),
                             (name("ledger", drop=["LEDGER_LOG_PATH"]), REPOINT + ":LEDGER_LOG_PATH_ABSENT")):
            with self.subTest(code):
                self.fresh_run()
                self.with_production(change)
                self.history("baseline", "decisions")
                self.assertEqual(self.begin(), ("NOT_READY:" + code, 0))
                self.assertIsNone(self.status_of(REPOINT))
                self.assertFalse(sr.status(self.run)["stopped"])

    def test_a_merge_already_made_or_a_moved_main(self):
        self.history("baseline", "decisions")
        self.assertEqual(refused(self.call, "begin", REPOINT), "NOT_READY:merge:MERGE_ALREADY_ON_MAIN")

    def test_the_tip_is_recorded_and_the_merge_must_be_newer(self):
        self.history("baseline", "decisions")
        self.assertIsNone(self.begin()[0])
        facts = sr.open_run(self.run, self.plan)[0].chain[-1]["facts"]
        self.assertEqual(facts["main_tip"], rs.merge_fixture()[1])

    def test_enough_of_the_six_hours_must_be_left(self):
        """At most 3 h 30 min after the baseline PASS (6 h minus 2 h 30 min for repoint, merge and new-resources)."""
        self.assertEqual(sr.REPOINT_TIME_RESERVE, dt.timedelta(hours=2, minutes=30))
        self.history("baseline", "decisions")
        run = sr.open_run(self.run, self.plan)[0]
        at = dt.datetime.fromisoformat(sr.chain_record(run.chain, "baseline", "PASS")["at"])
        with rs.before_the_merge():
            limit = at + dt.timedelta(hours=3, minutes=30)
            self.assertIsNone(refused(sr.repoint_readiness, run, self.frozen, limit))
            for late in (dt.timedelta(microseconds=1), dt.timedelta(hours=3)):
                self.assertEqual(refused(sr.repoint_readiness, run, self.frozen, limit + late),
                                 "NOT_READY:production-branch-repoint:BASELINE_TOO_OLD_FOR_THE_STEPS_AHEAD")

    def test_a_comparison_that_did_not_pass_does_not_count(self):
        now = dt.datetime.now(U)
        rows = [{"step": "baseline", "status": "PASS", "at": (now - dt.timedelta(hours=7)).isoformat()},
                {"step": "new-resources", "status": "UNKNOWN", "at": (now - dt.timedelta(hours=1)).isoformat()}]
        run = type("R", (), {"m": {"kind": "sitting"}, "chain": rows})()
        self.assertTrue(refused(sr.six_hour_rule, run, "closed-configuration", now).startswith("BASELINE_STALE:"))

    def test_no_comparison_at_all_is_too_old(self):
        run = type("R", (), {"chain": []})()
        self.assertEqual(refused(sr.repoint_readiness, run, self.frozen),
                         "NOT_READY:production-branch-repoint:BASELINE_TOO_OLD_FOR_THE_STEPS_AHEAD")

    def test_decisions_of_an_admission_run_wait_for_every_blocker_and_no_other_step_repeats_it(self):
        passed = lambda *names: type("R", (), {"m": {"kind": "admission"}, "chain": [  # noqa: E731
            {"step": n, "status": "PASS", "at": dt.datetime.now(U).isoformat()} for n in names]})()
        with patch.object(sr, "open_blockers", lambda n: ["D14"] if n == "admission" else []):
            ready = lambda name, *done: refused(sr.step_ready, passed(*done), {"kind": "admission"}, "admission", name, dt.datetime.now(U))  # noqa: E731
            self.assertEqual(ready("decisions", "baseline"), "ADMISSION_BLOCKED_BY_DECISIONS:D14")
            self.assertIsNone(ready("capacity", "baseline", "decisions"))

    def test_six_hours_count_from_the_latest_full_comparison(self):
        """Decision (a): the new-resources PASS replaces the baseline PASS; nothing else does."""
        now = dt.datetime.now(U)

        def run(**hours):
            return type("R", (), {"m": {"kind": "sitting"}, "chain": [
                {"step": s.replace("_", "-"), "status": "PASS", "at": (now - dt.timedelta(hours=h)).isoformat()} for s, h in hours.items()]})()
        stale = "BASELINE_STALE:STOP_AND_CONTACT_THE_COORDINATOR_NO_FRESH_RUN_RECOVERY"
        for r, code in ((run(baseline=9, merge=7, new_resources=1), None), (run(baseline=9, new_resources=6), None),
                        (run(baseline=9, new_resources=6.001), stale), (run(baseline=1), None), (run(baseline=7, merge=1), stale),
                        (run(merge=1), "PREVIOUS_STEP_NOT_PASS"), (run(baseline=1, new_resources=-0.1),
                                                                      "CLOCK_IS_BEHIND_THE_LAST_RECORD:IF_THE_NETWORK_SAYS_THE_SAME_TIME_WAIT_AND_NEVER_SET_IT")):
            self.assertEqual(refused(sr.six_hour_rule, r, "closed-configuration", now), code)


class AtFreeze(unittest.TestCase):
    def setUp(self):
        for p in rs.merge_patches():
            p.start()
            self.addCleanup(p.stop)

    def test_the_plan_is_written_only_if_the_sitting_passes(self):
        with patch.object(fp, "_sibling", lambda n: sr), rs.before_the_merge():
            self.assertEqual(fp.rehearsed(frozen_with()), {"steps_rehearsed": 24, "merge_proof": "REHEARSED"})
            with self.assertRaises(fp.Refused) as cm:
                fp.rehearsed(frozen_with(name("compliance", "COMPLIANCE_LEGAL_URL")))
            self.assertEqual(str(cm.exception), "NOT_READY:secret-commit:COMPLIANCE_LEGAL_URL_PRESENT")
            with patch.object(sr, "MAIN_REF", "refs/heads/none"):
                self.assertTrue(fp.rehearsed(frozen_with())["merge_proof"].startswith("NOT_REHEARSED:"))
        with patch.object(fp, "_sibling", lambda n: sr), self.assertRaises(fp.Refused) as cm:
            fp.rehearsed(frozen_with())
        self.assertEqual(str(cm.exception), "NOT_READY:merge:MERGE_ALREADY_ON_MAIN")
        self.assertEqual(fp.rehearsed({"kind": "admission"}), "NOT_FOR_ADMISSION")


if __name__ == "__main__":
    unittest.main()
