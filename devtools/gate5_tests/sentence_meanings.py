"""Round 25 (rt-mutagen R24-MUT-2): what the sentence of each code must MEAN, written here by hand and not taken from the table: words that stand in exactly one sentence of
credential_plan.HOW, then the codes that must lead to it. test_gate5_runner2_round25_right.py compares every code with them, and runner2_support.on_the_screen every refusal that leaves a command in
any test. A new code goes in here with its own meaning; one that is moved to another sentence is moved here only after somebody read both."""
MEANS = [
    ("does not have the form this step takes", """
        READBACK_SCHEMA REPOINT_SCHEMA STAGED_SCHEMA SECRET_COMMIT_SCHEMA CRASH_SCHEMA CAPACITY_SCHEMA CAPACITY_MEASUREMENT_SCHEMA CAPACITY_STORE_MEASUREMENT_SCHEMA
        CAPACITY_NONNEGATIVE_BYTE_COUNTS_REQUIRED CAPACITY_ALL_FIVE_STORES_REQUIRED COMMISSION_SCHEMA OWN_START_COMMANDS_SCHEMA TRIGGER_RUNS_SCHEMA CONVERGE_VALUES_SCHEMA IMAGES_BEFORE_SCHEMA LEDGER_SCHEMA LEDGER_SWITCH_SCHEMA
        EVIDENCE_MALFORMED EVIDENCE_NOT_AN_OBJECT EVIDENCE_DUPLICATE_KEY EVIDENCE_BAD_CHARACTER EVIDENCE_NON_FINITE_NUMBER EVIDENCE_TOO_MANY_VALUES EVIDENCE_KEY_COLLISION
        JSON_TOO_DEEP SCHEDULE_SCHEMA"""),
    ("not in the form the runner reads", """
        BASELINE_SCHEMA BASELINE_VALUE BASELINE_FIELD_MISSING BASELINE_UNKNOWN_KEY BASELINE_MALFORMED BASELINE_BAD_CHARACTER BASELINE_TOO_DEEP BASELINE_DUPLICATE_KEY
        BASELINE_NON_FINITE_NUMBER BASELINE_VARIABLE_NAME BASELINE_VARIABLE_NAME_DUPLICATE BASELINE_VARIABLE_NAMES_TOO_MANY BASELINE_EPHEMERAL"""),
    ("log_ends_at, which you wrote into the export", "BASELINE_VALUE:latestDeployment.log_ends_at"),
    ("two places of the export say different things", "BASELINE_INCONSISTENT VOLUME_ATTACHMENT VOLUME_IDS SERVICE_IDS"),
    ("captured_at first: it must be in UTC with a Z", "BASELINE_DEPLOYMENT_AFTER_THE_EXPORT"),
    ("Write it like 2026-12-24T18:05:09Z (day, T", """
        EVIDENCE_TIMESTAMP_INVALID EVIDENCE_TIMESTAMP_NOT_CANONICAL DEPLOYMENT_CREATED_AT_INVALID READBACK_CAPTURED_AT_INVALID CAPTURED_AT_NOT_CANONICAL CAPACITY_MEASURED_AT_NOT_CANONICAL"""),
    ("again with --evidence <file>", "EVIDENCE_REQUIRED PRE_EVIDENCE_REQUIRED"),
    ("again with --production-export <file>", "SECRET_COMMIT_EXPORT_REQUIRED COMMISSION_EXPORT_REQUIRED"),
    ("this step takes no such file", "STEP_TAKES_NO_EVIDENCE STEP_TAKES_NO_PRE_EVIDENCE STEP_TAKES_NO_PRODUCTION_EXPORT"),
    ("evidence file is larger than any right one", "EVIDENCE_TOO_LARGE"),
    ("changed while the question was on the screen", "EVIDENCE_CHANGED_AT_CONFIRMATION"),
    ("was used already by another step or another run", "EVIDENCE_ALREADY_USED"),
    ("given in each other's place, or the guard of another step", """
        THIS_IS_THE_GUARD_OF_secret-commit THIS_IS_THE_GUARD_OF_compliance-commission THE_GUARD_FILE_IS_NOT_GUARD_EVIDENCE THE_EXPORT_FILE_IS_GUARD_EVIDENCE"""),
    ("begins with an invisible mark", "EVIDENCE_HAS_A_BYTE_ORDER_MARK INPUT_HAS_A_BYTE_ORDER_MARK PLAN_HAS_A_BYTE_ORDER_MARK"),
    ("save it as plain UTF-8 text without a byte order mark", "EVIDENCE_NOT_UTF8 BASELINE_NOT_UTF8 BINDING_NOT_UTF8 PLAN_NOT_UTF8 INPUT_NOT_UTF8"),
    ("Do not delete or change it", "THIS_IS_A_FILE_OF_THE_RUNNER"),
    ("exchange nothing and give the same command again", "CODE_FILE_UNREADABLE"),
    ("a run takes only one", "NOT_READY:production-branch-repoint:BASELINE_TOO_OLD_FOR_THE_STEPS_AHEAD"),
    ("not decided yet: Railway still works on it", "COMPLIANCE_IS_STILL_STARTING"),
    ("Compliance ran past config.load, or railway config apply", "COMPLIANCE_STARTED_PAST_CONFIG_LOAD RAILWAY_CONFIG_APPLY_USED"),
    ("the guard file is not in its form", "GUARD_EVIDENCE_MALFORMED"),
    ("the names in the guard are not the ones Compliance must have", "COMPLIANCE_LEGAL_TOKENS_ABSENT COMPLIANCE_LEGAL_URL_PRESENT COMMISSION_GUARD_COMPLIANCE_NAMES"),
    ("Compliance has not ended its start yet. Wait", "COMPLIANCE_HAS_NOT_ENDED_ITS_START COMPLIANCE_RUNS_BEFORE_COMMISSIONING"),
    ("did not stop where it must stop before it is commissioned", "COMPLIANCE_DID_NOT_STOP_AT_CONFIG_LOAD"),
    ("shows staged changes, and at this point none may be waiting", "BASELINE_STAGED STAGED_CHANGES_PRESENT STAGED_VOLUME_CHANGES"),
    ("not every change of this step is staged yet", "CONVERGE_STAGED_MISSING"),
    ("if one of the two is live already, a Deploy was pressed too early and the one-shot may have run: change nothing", "COMMISSION_LEDGER_URL_NOT_STAGED COMMISSION_START_COMMAND_NOT_STAGED"),
    ("Type no value for any of them", "STAGED_INCOMPLETE SECRET_COMMIT_STAGED_INCOMPLETE"),
    ("what is staged is not exactly what this step stages", "STAGED_MISMATCH STAGED_SERVICES_NOT_FROZEN_PHASE COMMISSION_STAGED_MISMATCH REPOINT_STAGED_MISMATCH"),
    ("do not change production to make it fit", """
        BASELINE_DRIFT BASELINE_DRIFT_FIELDS BASELINE_DEPLOY_DRIFT BASELINE_SOURCE_DRIFT BASELINE_TCP_PROXY_DRIFT COMMISSION_DRIFT SECRET_COMMIT_DRIFT CONVERGE_BEGIN_DRIFT
        OWNER_START_COMMAND_PRESENT START_COMMAND_NOT_PLAN VOLUME_FACTS LEDGER_SETTINGS_CHANGED LEDGER_VARIABLES_CHANGED LEDGER_LOG_PATH_ABSENT ADMISSION_UNNAMED_CHANGE"""),
    ("not what the frozen plan leaves at the end", "END_STATE_NOT_THE_PLANS"),
    ("not every value of this step has reached production", "CONVERGE_INCOMPLETE CONVERGED_INCOMPLETE CONVERGE_VALUE"),
    ("observer does not have the first due time that this close needs", "CONVERGE_FIRST_DUE_NOT_READ_BACK"),
    ("this step changes nothing on Railway", "ADOPT_INCOMPLETE"),
    ("changed on Railway since closed-configuration", "INVENTORY_NOT_CONVERGED"),
    ("not those of zbm-zbc production that the plan was made for", """
        BASELINE_TARGET_NOT_FROZEN BASELINE_SERVICE_ID_DRIFT BASELINE_VOLUME_ID_DRIFT BASELINE_VOLUME_ATTACHMENT_DRIFT EXISTING_SERVICE_SET VOLUME_OWNERS TARGET_NAMES TARGET_IDS TARGET
        TARGET_CHANGED ROLE_SET ID_MISMATCH NEW_IDS_NOT_ADOPTED INVENTORY_SERVICE INVENTORY_INCOMPLETE NAMES"""),
    ("client-portal must still be empty at this point", "BASELINE_PORTAL_NOT_EMPTY"),
    ("a word for the state of a deployment that this runner does not know", "DEPLOYMENT_STATUS_NOT_KNOWN"),
    ("made before sitting 1 ended", "BASELINE_NOT_AFTER_SITTING_1"),
    ("the same file as at the begin of the step", "CONVERGED_SAME_AS_BEGIN"),
    ("every line with ZBM_BACKUP of its newest deployment, whole, from the start of that log on", "SUPERVISOR_LOG_ROW SUPERVISOR_LOG_LINE SUPERVISOR_LOG_SERVICES"),
    ("the lines are not in the order in which they were written, or the first ones are missing", "SUPERVISOR_LOG_ORDER"),
    ("what stands before a line of this log is no time that can be read exactly", "SUPERVISOR_LOG_TIME"),
    ("the log of the observer has to be read after the export", "OBSERVER_LOG_OLDER_THAN_THE_EXPORT"),
    ("the observer has started anew and has not proved since then that its mails arrive", "NO_MAIL_SINCE_ITS_LAST_START"),
    ("the last mail of the observer was not taken for both addresses", "THE_LAST_MAIL_DID_NOT_REACH_YOU"),
    ("its volume was armed by an earlier start for another first backup, and that number stays on the volume", "OBSERVER_VOLUME_KEEPS_ANOTHER_FIRST_DUE"),
    ("the observer told a trouble that is no test, and its log has no line OVER for it yet", "THE_OBSERVER_TOLD_A_TROUBLE"),
    ("these lines are the log of another service", "SUPERVISOR_LOG_OF_ANOTHER"),
    ("these lines are not the log of the deployment named beside them", "SUPERVISOR_LOG_OF_ANOTHER_DEPLOYMENT"),
    ("the log of the coordinator has to be the last thing that you read, after the other logs and after the export", "COORDINATOR_LOG_NOT_READ_LAST"),
    ("whether the business is open is not in the file, and a trigger that ends well does not show it", "COORDINATOR_LOG_NOT_SHOWN"),
    ("the export was taken, or a log read, before a trigger that nobody answers would have ended with an error", "THE_TRIGGER_MAY_STILL_ASK"),
    ("A later good start does not take that line away, only a new deployment does", "SUPERVISOR_DID_NOT_START"),
    ("it is not shut, new and unfenced, as it must be here. Do not deploy it again", "OWNER_NOT_CLOSED_AND_NEW"),
    ("all are open, but the coordinator says that the next backup cannot begin", "NO_BACKUP_CAN_BEGIN"),
    ("Any other last reason than the two good ones that the step names, also beside open true: give the command repair reopen as the step says. Then make both files new. The same again after that: change nothing more", "COORDINATOR_NOT_OPEN"),
    ("A backup or reopening goes on, also with a silent service: wait until it ends", "COORDINATOR_NOT_OPEN"),
    ("It says fenced true: when no backup and no reopening goes on (the last line of the coordinator), deploy it once more, then the coordinator service. Anything else: give the command repair reopen as the step says. Then make both files new", "OWNER_NOT_OPEN"),
    ("it says that the observer waits for the first backup", "OBSERVER_NOT_ARMED"),
    ("that cannot be changed by another deployment. Change nothing on Railway", "OBSERVER_ARMED_FOR_ANOTHER_DUE"),
    ("the observer could not send its alerts, and its log does not say that it can again", "OBSERVER_CANNOT_TELL"),
    ("Within an hour of its first try: the same number once more. Later or in doubt, or if another alert came after it or the observer was deployed again since: look at the mail provider, then the next number, because the old one sends nothing any more", "TEST_ALERT_NOT_ACCEPTED"),
    ("one of the provider_message_ids that stand in the last line of the accepted test alert", "ALERT_RECEIPT_NOT_OF_THE_TEST_ALERT"),
    ("the request through the coordinator must have answered 200", "COORDINATOR_DOES_NOT_ANSWER"),
    ("takes a second file: --production-export, a full export of production, made after the last deployment of this step", "CLOSE_EXPORT_REQUIRED"),
    ("shows another newest deployment of this service than the file of this step", "THE_EXPORT_SHOWS_ANOTHER_DEPLOYMENT"),
    ("make no second one by yourself and contact the coordinator", "THE_EXPORT_SHOWS_NO_CRASH"),
    ("too close to the begin of the step to prove anything", "CONVERGED_VALUES_NOT_AFTER_BEGIN"),
    ("is not running yet. Wait", "SERVICE_NOT_RUNNING_YET"),
    ("no deployment of its own that this step can count", """
        DEPLOYMENT_NOT_AFTER_THE_COMMIT DEPLOYMENT_NOT_AFTER_BEGIN NOT_DEPLOYED_SINCE NOT_DEPLOYED DEPLOYMENT_GONE READBACK_REPLAYED DEPLOYMENT_NOT_THE_ONE_SEEN_LAST
        DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST SERVICE_NOT_RUNNING"""),
    ("newer than the time the file itself was read", "DEPLOYMENT_CREATED_AFTER_READBACK"),
    ("wrote another creation time for this same deployment", "DEPLOYMENT_CREATED_AT_CHANGED"),
    ("a deployment id was copied into the wrong place", "READBACK_DEPLOYMENT_ID READBACK_DEPLOYMENT_IDS_NOT_DISTINCT READBACK_ID_OF_OTHER_SERVICE ID_IS_A_* CRASH_DEPLOYMENT_ID"),
    ("exactly the services this step names, each once", "READBACK_SERVICE_SET REPOINT_SERVICE_SET IMAGES_BEFORE_SERVICE_SET SECRET_COMMIT_LIVE_NAMES_SERVICES"),
    ("does not show the repository, branch or commit", "READBACK_NOT_PRODUCTION_* REPOINT_SOURCE REPOINT_COMMIT IMAGES_BEFORE_COMMIT"),
    ("an image digest is not one, or is the same for two services", "IMAGE_DIGEST IMAGE_DIGEST_OF_TWO_SERVICES IMAGE_DIGEST_OF_ANOTHER_SERVICE"),
    ("Redeploy on ITS row, no new build", "REPOINT_IMAGE_CHANGED"),
    ("does not run the image it ran before, or the digest was copied wrong. Copy the digest of the running deployment again. If it is really another image, change nothing more", "READBACK_IMAGE_NOT_REPOINT_IMAGE"),
    ("from the ledger switch on the Ledger must run its NEW owner image", "READBACK_LEDGER_NOT_OWNER_IMAGE"),
    ("the plan does not name the owner image of the Ledger", "LEDGER_OWNER_IMAGE_NOT_IN_PLAN"),
    ("says that this step was begun there. It starts once per production. Put nothing back", "ONE_TIME_STEP_BEGUN_IN_ANOTHER_DIRECTORY"),
    ("too little room on the disk of this Mac for a step that starts once", "TOO_LITTLE_ROOM_ON_THE_DISK"),
    ("the export says something of Compliance that must not be", "THE_EXPORT_SAYS_WHAT_MUST_NOT_BE"),
    ("read before a deployment that nobody could explain", "FILE_OLDER_THAN_A_FINDING"),
    ("the runner looked at this service later than that, and another deployment was the newest", "DEPLOYMENT_TIME_BEFORE_A_LOOK_THAT_DID_NOT_SHOW_IT"),
    ("it proves nothing against that one. Look at Compliance on Railway, take a new export", "EXPORT_OLDER_THAN_A_DOUBT"),
    ("Only one can be right: look at both again", "COMPLIANCE_RUNS_AND_ITS_LOG_ENDS"),
    ("production itself shows that this step was started before. It starts once per production", "THIS_STEP_WAS_STARTED_BEFORE"),
    ("nobody can say whether this step was begun there", "ONE_TIME_STEP_NOT_KNOWN_FROM_ANOTHER_DIRECTORY"),
    ("Take the row of the one that runs now", "IMAGES_BEFORE_NOT_RUNNING"),
    ("path of the Ledger's log is not one on its volume", "LEDGER_LOG_PATH_NOT_ON_VOLUME LEDGER_LOG_PATH_NOT_THE_PLANS LEDGER_VOLUME_CHANGED"),
    ("the names of Compliance on Railway are not those this step leaves", "COMMISSION_LEDGER_URL_STILL_ON_COMPLIANCE LEDGER_SWITCH_COMPLIANCE_NAMES"),
    ("the guard and the export beside it say different things", "GUARD_AND_EXPORT_DISAGREE"),
    ("one row for every deployment Compliance ever had", "GUARD_HAS_FEWER_ROWS_THAN_COMPLIANCE_HAS_DEPLOYMENTS"),
    ('the row "before" names a deployment that was made only after', "BEFORE_WAS_MADE_AFTER_THE_BEGIN"),
    ("Never set the clock by hand", "CLOCK_IS_BEHIND_THE_LAST_RECORD"),
    ("just before you approved the last commit of this step", """
        COMMITTED_AT_NEEDS_THE_SECONDS COMMITTED_AT_SERVICES COMMITTED_AT_REQUIRED COMMITTED_AT_NOT_READ COMMITTED_AT_NOT_AFTER_THE_BEGIN COMMITTED_AT_AFTER_THE_READBACK"""),
    ("the five stores were measured too long ago", "CAPACITY_FRESH_MEASUREMENT_REQUIRED"),
    ("a store is too large, too full or measured as empty", "CAPACITY_HOLD CAPACITY_EMPTY_MEASUREMENT"),
    ("in the same file, as end_state_export", "CAPACITY_END_STATE_EXPORT_REQUIRED"),
    ("the address the health of the portal was read from", "CAPACITY_PORTAL_HEALTH_ADDRESS"),
    ("the domain of the portal in the export is not the one", "PORTAL_DOMAIN_IS_NOT_WHERE_ITS_HEALTH_WAS_READ"),
    ("not exactly the names the credential writer wrote", "SECRET_COMMIT_NAMES_NOT_WRITER_STATE SECRET_COMMIT_NAMES_NOT_BEGIN_EXPORT SECRET_COMMIT_SERVICES_NOT_WRITER_STATE"),
    ("not those it must have after this commit", "SECRET_COMMIT_LIVE_NAMES"),
    ("the output of the one-shot does not prove", "COMMISSION_NOT_CLOSED COMMISSION_RESTART_PROOF"),
    ("Take deployment_status out of the file", "DEPLOYMENT_STATUS_IS_NOT_PROOF"),
    ("this step starts once per production, and the steps from here to schedule-activation need more time than is left", "TOO_LITTLE_TIME_FOR_THE_STEPS_AHEAD"),
    ("still has the start command of the one-shot", "COMMISSION_START_COMMAND_NOT_RESTORED"),
    ("is still the one-shot, and a Redeploy would run it again", "COMMISSION_NOTHING_DEPLOYED_AFTER_THE_ONE_SHOT"),
    ("the settings and the export never show which start command really runs", "OWN_START_COMMANDS_NOT_SHOWN"),
    ("was read from another deployment than the newest one", "START_COMMAND_OF_ANOTHER_DEPLOYMENT"),
    ("do not press Redeploy, it would repeat the same command", "START_COMMAND_NOT_THE_PLANS"),
    ("no deployment made after your readback (captured_at) runs them", "TRIGGER_NOT_DEPLOYED_AFTER_THE_READBACK"),
    ("this deployment still runs the one-shot", "COMMISSION_ONE_SHOT_WOULD_RUN_AGAIN"),
    ("Compliance should end at config.load here", "COMMISSION_COMPLIANCE_ENDED_ELSEWHERE"),
    ("the digest of the log was copied from another place", "COMMISSION_LOG_DIGEST_IS_ANOTHER_VALUE_OF_THIS_RUN"),
    ("the health or the login check of this service is not good", "OWNER_NOT_HEALTHY"),
    ("the alert that arrived in the inbox", "ALERT_RECEIPT_INVALID ALERT_RECEIPT_REUSED"),
    ("switched off by SEO_KILLED_CAPABILITIES", "SEO_KILL_SWITCH_NOT_ENGAGED"),
    ("the crash and its e-mail are not proven yet", "CRASH_EMAIL_NOT_PROVEN"),
    ("not the crash that was made for this step", "CRASH_NOT_AFTER_BEGIN CRASH_DEPLOYMENT_ALREADY_RECORDED"),
    ("read the SAME crash again", "CRASH_AFTER_THE_READBACK"),
    ("only the service the step names may be crashed", "CRASH_TARGET_NOT_APPROVED"),
    ("the schedule or its switch is not as the step sets it", "SCHEDULE_READBACK"),
    ("not the one this sitting recorded when closed-configuration was closed", "FIRST_DUE_INVALID"),
    ("too little time is left before the first backup is due", "FIRST_DUE_IN_PAST FIRST_DUE_TOO_SOON"),
    ("git could not answer for sure", "MERGE_COMMIT_UNVERIFIABLE"),
    ("not the one that brought the reviewed lane to main", """
        MERGE_COMMIT_IS_REVIEWED_HEAD MERGE_COMMIT_NOT_ON_MAIN MERGE_COMMIT_NOT_AFTER_BASE MERGE_COMMIT_NOT_THE_MERGE MERGE_COMMIT_CHANGED_NOTHING MERGE_REVIEWED_HEAD_NOT_PLAN"""),
    ("what is on main is not exactly what was reviewed", """
        MERGE_SECOND_PARENT_NOT_REVIEWED_HEAD MERGE_DOES_NOT_CONTAIN_REVIEWED_HEAD MERGE_REVERTED_ON_MAIN MERGE_DONE_BEFORE_REPOINT MERGE_LANE_EMPTY"""),
    ("a new review and a new freeze are needed", "MERGE_ALREADY_ON_MAIN MAIN_MOVED_NOT_IN_REVIEWED_HEAD REVIEWED_HEAD_HAS_OTHER_CODE"),
    ("would refuse already now", "NOT_READY"),
    ("it counts as no. If something on the screen", "NOT_APPROVED"),
    ("If Railway itself shows another image", "REPLACEMENT_NOT_CONFIRMED"),
    ("nobody could rule out that a service was rolled back", "HAND_DEPLOYMENT"),
    ("needs a real terminal window", "TERMINAL_REQUIRED TERMINAL_UNAVAILABLE"),
    ("you interrupted at the question", "INTERRUPTED_NOTHING_BEGUN INTERRUPTED_NOTHING_STOPPED"),
    ("no step of this name", "UNKNOWN_STEP"),
    ("an earlier step is not closed PASS yet", "PREVIOUS_STEP_NOT_PASS"),
    ("begun already and is never begun twice", "STEP_ALREADY_BEGUN_NO_RETRY"),
    ("it was never begun, or it is closed already", "STEP_NOT_OPEN"),
    ("belongs to the other kind of run", "STEP_NOT_IN_ADMISSION_RUN STEP_NOT_IN_RUN_KIND ADMISSION_NOT_IN_SITTING1"),
    ("--result takes PASS or FAIL", "RESULT"),
    ("the run is stopped and stays stopped; nothing can be begun", """
        RUN_STOPPED RUN_STOPPED_DURING_RECORD RUN_STOPPED_DURING_COMMAND RUN_STOPPED_BEFORE_WRITER RECORD_LINK_ERROR_RUN_STOPPED WRITER_STATE_WITHOUT_LATCH_RUN_STOPPED STOP_DURING_WRITER"""),
    ("the run is stopped for good. Do nothing more on Railway", "STEP_FAILED_STOPPED STOP_NOT_ANCHORED"),
    ("no place took the stop", "STOP_NOT_WRITTEN"),
    ("could not be read whether this run is stopped", "STOP_FILE_UNREADABLE"),
    ("another command is working on this run. Wait", "RUN_LOCKED"),
    ("an open decision blocks this step", "OPEN_DECISIONS ADMISSION_BLOCKED_BY_DECISIONS"),
    ("the file of decisions is not the one this run was begun with", "DECISIONS_CHANGED DECISIONS_NOT_CONFIRMED"),
    ("(open_decisions.json) is not in its form", """
        DECISIONS_SCHEMA DECISIONS_EMPTY DECISIONS_ID DECISIONS_DUPLICATE_ID DECISIONS_BLOCKS_EMPTY DECISIONS_BLOCKS_NOT_A_STEP DECISIONS_TEXT_CHARACTER DECISIONS_TEXT_FORM
        DECISIONS_DUPLICATE_KEY DECISIONS_MALFORMED DECISIONS_NOT_AN_OBJECT DECISIONS_NOT_UTF8 DECISIONS_NON_FINITE_NUMBER DECISIONS_BAD_CHARACTER DECISIONS_TOO_DEEP DECISIONS_TOO_LARGE
        DECISIONS_ADMISSION_CHANGES"""),
    ('"checked" must have every check of this step', "ATTESTATION_INCOMPLETE ATTESTATION_CHECKS_NOT_STEP"),
    ("admission_run_id is the run_id", "ADMISSION_RUN_ID_REQUIRED ADMISSION_RUN_ID_NOT_THIS_RUN"),
    ("not a private directory for a run", "RUN_DIR_MUST_BE_PRIVATE RUN_DIR_MODE_0700 RUN_DIR_IS_THE_RUNNERS_OWN"),
    ("a copy stops nothing", "THIS_IS_A_COPY_OF_A_RUN_DIRECTORY"),
    ("there is no directory at the path given with --run", "RUN_DIR_MISSING"),
    ("the run directory could not be read", "RUN_DIR_UNREADABLE RUN_STATE_UNREADABLE"),
    ("this is not the run's own directory", "RUN_DIR_NOT_BOUND_TO_MANIFEST"),
    ("in the run directory that the runner does not know. Change nothing in it and contact the coordinator", "RUN_DIR_UNEXPECTED_ENTRY RUN_DIR_NOT_EMPTY"),
    ("cannot take a new run any more", "RUN_DIR_ANCHORED INIT_HALF_DONE_USE_A_NEW_RUN_DIRECTORY RUN_STOPPED:USE_A_NEW_RUN_DIRECTORY"),
    ("there is no run in this directory yet", "RUN_NOT_INITIALISED"),
    ("there is a run in this directory already", "RUN_ALREADY_INITIALISED"),
    ("a file of this run, or its item in the keychain, is not what", """
        MANIFEST_SCHEMA MANIFEST_HMAC_INVALID MANIFEST_MISSING MANIFEST_MALFORMED MANIFEST_NOT_UTF8 RECORD_SCHEMA RECORD_HMAC_INVALID RECORD_NOT_BOUND_TO_RUN RECORD_TOO_LARGE
        RECORD_TRANSITION RECORD_EXISTS RECORD_MISSING RECORD_MALFORMED CHAIN_BROKEN CHAIN_GAP CHAIN_HEAD_INVALID CHAIN_HEAD_MISMATCH EVIDENCE_REUSED_IN_CHAIN RUN_DIR_ANCHOR_INVALID
        RUN_DIR_ANCHOR_MISMATCH KEYSTORE_ITEM_MISSING ONE_TIME_LATCH_HELD_BY_ANOTHER_RUN"""),
    ("the keychain did not answer. Unlock it", "KEYSTORE_READ_FAILED KEYSTORE_WRITE_FAILED"),
    ("something that is no key of a run", "KEYSTORE_KEY_INVALID"),
    ("there is no macOS keychain here", "KEYSTORE_UNAVAILABLE"),
    ("another run is writing down its evidence just now", "EVIDENCE_REGISTRY_BUSY"),
    ("Put nothing back, take nothing away, look on Railway what was done last, and call the coordinator", """
        EVIDENCE_REGISTRY EVIDENCE_REGISTRY_MISSING EVIDENCE_REGISTRY_BROKEN EVIDENCE_REGISTRY_CONFLICT EVIDENCE_REGISTRY_UNANCHORED EVIDENCE_REGISTRY_ANCHOR_INVALID EVIDENCE_REGISTRY_ENTRY
        EVIDENCE_MARKER_MALFORMED"""),
    ("the disk gave no answer when the runner looked at its own record", "EVIDENCE_REGISTRY_UNREADABLE"),
    ("can be started only once for this production", "ONE_TIME_STEP_ALREADY_STARTED ONE_TIME_LATCH_LOST ONE_TIME_STEP_WAS_BEGUN_ITS_RECORD_IS_GONE"),
    ("Give the same command with the original file", "PLAN_CHANGED PLAN_NOT_BOUND_TO_RUN PLAN_KIND_NOT_RUN_KIND PLAN_TARGET_NOT_BOUND_TO_RUN"),
    ("this file is no frozen plan, or a damaged one", """
        FROZEN_PLAN PLAN_TARGET PLAN_INPUT_SET PLAN_REVIEWED_HEAD_NOT_PINNED PLAN_REVIEWED_HEAD_NOT_FOR_ADMISSION PLAN_MALFORMED PLAN_NOT_AN_OBJECT PLAN_DUPLICATE_KEY
        PLAN_BAD_CHARACTER"""),
    ("does not lead production to where it must be", """
        PLAN_DOES_NOT_CONVERGE PLAN_LEDGER_LOG_PATH PLAN_OPERATION_TARGET PLAN_OPERATION_UNKNOWN PLAN_PHASE PLAN_TEMPLATE PLAN_TOPOLOGY UNEXPECTED_SLOT CONVERGE_VALUES_TARGET_HAS_SECRET
        PRODUCTION_COMMIT_MISMATCH"""),
    ("the program files are not the ones the plan or the run was made with", """
        CODE_DRIFT INPUT_DRIFT WRITER_CODE_DRIFT CODE_FILE_MISSING CODE_FILE_TOO_LARGE CODE_LIST_INVALID CODE_MODULE_LOAD_FAILED"""),
    ("that does not belong to the program", "CODE_UNLISTED"),
    ("source files of the Compliance image", "IMAGE_SOURCE_DRIFT IMAGE_SOURCE_MISSING"),
    ("this Python cannot do what the runner needs", "THIS_PYTHON_CANNOT_WORK_INSIDE_AN_OPEN_DIRECTORY TZDATA_UNAVAILABLE"),
    ("an admission run is set up with init", "ADMISSION_RUN_INIT_REQUIRED"),
    ("again with --sitting1 <the run directory of sitting 1>", "SITTING1_REQUIRED"),
    ("for the admission plan add --kind admission", "SITTING1_ONLY_FOR_ADMISSION"),
    ("the plan is the wrong file: give the same command with the admission plan", "SITTING1_ONLY_FOR_ADMISSION_RUN"),
    ("the directory given as sitting 1 is this run's own", "SITTING1_IS_THIS_RUN"),
    ("the directory of sitting 1 is not where it was", "SITTING1_NOT_FOUND"),
    ("sitting 1 could not be read: the disk gave no answer", "SITTING1_UNREADABLE"),
    ("another command is working on sitting 1", "SITTING1_LOCKED"),
    ("not the finished sitting 1 that the plan was made from", """
        SITTING1_NOT_A_SITTING_RUN SITTING1_NOT_COMPLETE SITTING1_NOT_THE_PLANS SITTING1_CHANGED SITTING1_TARGET_MISMATCH SITTING1_END_STATE_NOT_RECORDED"""),
    ("sitting 1 is stopped, and with it this admission run", "SITTING1_STOPPED"),
    ("again with --binding <file>", "BINDING_REQUIRED BINDING_MUST_BE_PRIVATE"),
    ("make the binding again from it with writer_binding.py", """
        BINDING_INVALID BINDING_NOT_RUN_TARGET BINDING_NOT_INVENTORY BINDING_NOT_NEW_RESOURCES BINDING_SHA_MISMATCH INVENTORY_EXPIRED_AT_READY BINDING_MALFORMED
        BINDING_DUPLICATE_KEY"""),
    ("Find them in the password manager first", "CUSTODY_NOT_CONFIRMED"),
    ("not as the writer needs them before it starts", "WRITER_PRECHECK"),
    ("names a variable it had no reason to write", "WRITER_NAMES_THAT_WERE_THERE_BEFORE WRITER_NAME_NOT_IN_THE_CREDENTIAL_PLAN"),
    ("Look whether railway is signed in and the export and the binding are fresh", "WRITER_PREFLIGHT_NOTHING_BEGUN"),
    ("did not get its go-ahead. Never start it in another way", "WRITER_TIMEOUT WRITER_READY_INVALID WRITER_NOT_RELEASED WRITER_PREFLIGHT CHAIN_HEAD_MOVED_BEFORE_WRITER PREPARED_BYTES_LEFT_NO_GO"),
    ("Give begin secret-provision to the runner", "WRITER_IS_STARTED_BY_THE_SITTING_RUNNER_ONLY"),
    ("it can be started only once. Do not start it again", "WRITER_NOT_COMPLETE WRITER_STATE_MISSING WRITER_STATE_ALREADY_PRESENT WRITER_STATE_NO_NAMES"),
    ("writer-state.json could not be read now", "WRITER_STATE_UNREADABLE"),
    ("writer-state.json is not what the writer wrote", """
        WRITER_STATE_CHANGED WRITER_STATE_SCHEMA WRITER_STATE_TOO_MANY_NAMES WRITER_STATE_MALFORMED WRITER_STATE_MAY_CONTAIN_SECRET WRITER_STATE_NOT_UTF8 WRITER_STATE_DUPLICATE_KEY"""),
    ("did not take the writer's last file", "WRITER_STATE_NOT_ON_DISK"),
    ("its full 40 characters", "REVIEWED_HEAD_REQUIRED REVIEWED_HEAD_COMMIT"),
    ("belongs only to a sitting plan. Give the same command again without it", "REVIEWED_HEAD_NOT_FOR_ADMISSION"),
    ("a file at the output path already", "OUT_EXISTS"),
    ("the output must be written below ~/.codex/private", "OUT_MUST_BE_PRIVATE"),
    ("could not be read or is no JSON", "INPUT_NOT_READ INPUT_IS_NO_JSON INPUT_NOT_AN_OBJECT"),
    ("the disk did not take the file that this command writes", "THIS_DISK_DID_NOT_TAKE_THE_BINDING THIS_DISK_DID_NOT_TAKE_THE_PLAN THIS_DISK_DID_NOT_TAKE_THE_VALUES"),
    ("the disk gave no answer about the folder of the output path", "OUT_FOLDER_CANNOT_BE_LOOKED_AT"),
    ("the Railway command line of this terminal is not the one version", "RAILWAY_COMMAND_LINE_OF_ANOTHER_VERSION RAILWAY_COMMAND_LINE_DOES_NOT_ANSWER"),
    ("the folder of the output path is not there", "OUT_FOLDER_IS_NOT_THERE"),
    ("the file name of the output is too long", "OUT_NAME_TOO_LONG"),
    ("is JSON, but not an export of production", "INPUT_IS_NO_EXPORT"),
    ("it says what was recorded and what comes next. Send the whole screen", "UNEXPECTED"),
    ("Use no plan and no binding file of this command", "PLAN_NOT_MADE BINDING_NOT_MADE"),
    ("the plan, or what Railway answered, is not of zbm-zbc", "NOT_THE_AUTHORIZED_TARGET NOT_THE_PLAN_SERVICE"),
    ("the plan names a variable that this step does not read", "CREDENTIAL_NAME_IN_PLAN NAME_NOT_IN_OUR_PLAN"),
    ("does not show a value the plan sets", "VALUE_MISSING"),
    ("the values were not read to the end", "READBACK_NOT_DONE"),
    ("since production was last compared in full", "BASELINE_STALE"),
    ("Set up a new admission run", "ADMISSION_BASELINE_STALE ADMISSION_CAPACITY_STALE"),
    ("looks like a password or key", "EVIDENCE_MAY_CONTAIN_SECRET BASELINE_MAY_CONTAIN_SECRET BASELINE_CREDENTIAL"),
    ("Nothing was announced as done", "NOT_DONE"),
    ("the window or the program that shows the text is gone", "CANNOT_PRINT"),
    ("by an earlier `stop` or a STOP file, and that holds", "THE_EARLIER_STOP_HOLDS"),
    ("Take the time of the commit from the activity", "COMMITTED_AT_IS_THE_TIME_OF_A_DEPLOYMENT"),
    ("staged over a value that the writer set", "SECRET_COMMIT_STAGED_OVER_LIVE"),
    ("the guard file says something that would end this run", "THE_GUARD_SAYS_WHAT_MUST_NOT_BE"),
    ("was read before another file that this run doubted or could not judge", "GUARD_OLDER_THAN_A_DOUBT"),
    ("So no guard counts before the time in the line above", "CLOCK_WAS_AHEAD THE_CLOCK_JUMPED_TOO_OFTEN"),
    ("so many guard files that no more can be written down", "NO_NUMBER_IS_LEFT TOO_MANY_FILES_THAT_COULD_NOT_BE_JUDGED"),
    ("a doubt that this run recorded earlier could not be read", "GUARD_DOUBT_NOT_READ"),
    ("type its name by hand with plain letters", "RUN_DIR_NAME_CANNOT_BE_READ_AGAIN"),
    ("it is an error in the program, not in what you did", """
        CAUSE_WITHOUT_A_ROW UNKNOWN_EVIDENCE_KIND EXPECTED_STEP STAGED_STEP_UNKNOWN STAGED_STEP_REQUIRED ATTESTATION_STEP_UNKNOWN KIND RUN_KIND INPUTS KEYSTORE_RUN_ID KEYSTORE_DIR_ID
        KEYSTORE_REGISTRY_ID KEYSTORE_ONETIME_ID KEYSTORE_VALUE BINDING_SHA_MISSING WRITER_PLANNED_WRITES_NOT_RECORDED WRITER_STATE_NOT_RECORDED FIRST_DUE_NOT_RECORDED
        COMMITTED_AT_NOT_RECORDED CONVERGE_ROLES_NOT_RECORDED IMAGES_BEFORE_NOT_RECORDED REPOINT_IMAGES_NOT_RECORDED MERGE_MAIN_TIP_NOT_RECORDED MERGE_REVIEWED_HEAD_NOT_PINNED
        WRITER_TARGET_NOT_RUN_TARGET REHEARSAL_HAS_NO_EVIDENCE REHEARSAL_IS_FOR_A_SITTING"""),
]
# A code without a row of its own is known by its end.
ENDS = [
    ("this step is not begun, or its record cannot be found", "_STEP_NOT_BEGUN"), ("too old, or was read before the last record", "_NOT_FRESH"),
    ("captured_at is missing or not written like", "_CAPTURED_AT_INVALID"), ("not of the project and environment of the plan", "_NOT_PLAN_TARGET"),
    ("the export was made too early for this step", "_NOT_AFTER_LAST_RECORD _NOT_AFTER_BEGIN"), ("client-portal must still be empty", "_PORTAL_NOT_EMPTY"),
    ("Check the path you typed and that it is an ordinary file", "_UNREADABLE"), ("a folder, a link or something else", "_NOT_A_REGULAR_FILE"),
    ("larger than any right one. Check that it is the right file", "_TOO_LARGE"), ("The checklist lists its keys", "_SCHEMA"),
    ("damaged or was not saved as plain JSON text",
     "_MALFORMED _NOT_AN_OBJECT _DUPLICATE_KEY _NOT_UTF8 _BAD_CHARACTER _NON_FINITE_NUMBER _TOO_MANY_VALUES _TOO_DEEP _INCOMPLETE"),
]
# Words before another code, and what the sentence begins with. The first two never repeat what the code behind them asks for.
BEFORE = {"PASS_COMMITTED_THEN_": "the step IS closed PASS", "STEP_IS_BEGUN_THEN_": "the step IS begun", "SITTING1_": "this is about sitting 1: ",
          "NEW_IDS_": "this is about the second file", "INVENTORY_": "this is about the fresh export"}
ONLY_THAT = ("PASS_COMMITTED_THEN_", "STEP_IS_BEGUN_THEN_")


def meaning(code):
    """The words that must stand in the sentence of this code, or None where nobody wrote them down."""
    rows = [(len(x), words) for words, codes in MEANS for x in codes.split() if code == x or code.startswith(x + ":") or x.endswith("*") and code.startswith(x[:-1])]
    if rows:
        return (max(rows)[1],)
    word = code.split(":")[0]
    end = next(((words,) for words, ends in ENDS if word.endswith(tuple(ends.split()))), None)
    before = next((x for x in BEFORE if code.startswith(x)), None)
    if before is None:
        return end
    behind = () if before in ONLY_THAT else meaning(code[len(before):])
    return end if behind is None else (BEFORE[before], *behind)
