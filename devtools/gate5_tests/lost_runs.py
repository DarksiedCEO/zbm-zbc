"""Round 21/22 (J3, J6, J7, J13, J22; K8, K17): every way a run can still be lost, in one place. docs/deploy/gate5-sitting-checklist.md has this list, written from
here (python3 devtools/gate5_tests/lost_runs.py); test_gate5_runner2_round21_texts compares them, and each row names the test that shows it."""
import sys
import textwrap
from pathlib import Path

CHECKLIST = Path(__file__).resolve().parents[2] / "docs/deploy/gate5-sitting-checklist.md"
BEGIN, END = "<!-- lost runs: begin -->\n", "<!-- lost runs: end -->\n"
LOST_RUNS = (  # (what happens, the test that shows it)
    ("A kill, Ctrl-C, TERM, HUP, a power cut or a full disk in the instant between a record's key-store head and its file: the bytes of the record "
     "are then left under a name that begins with `.new-`. (Without them a file is missing: nothing is ended, row 7.) A kill in the instant after the file is in place leaves the "
     "same bytes too: if that file is then lost before the next command, it reads as such a crash.",
     "test_gate5_runner2_round21_looks.OneFault.test_secret_provision"),
    ("The key store takes that head, does not say so, and does not show it when asked four more times over 3.5 seconds (all within 30 seconds).",
     "test_gate5_runner2_round20_ends.HeadAnswer.test_with_and_without_an_answer"),
    ("secret-provision: anything that ends the writer after GO before it is done; or, between its last answer before the record and GO (one write to the key store "
     "and a few milliseconds), the end of the writer, a kill, a run directory "
     "or a key store that cannot be looked at for 2 seconds, or a removal of the prepared bytes or a directory sync that fails four times in 3.5 seconds. The writer starts once per project, "
     "whatever happened (R6-Q1).", "test_gate5_runner2_round21_looks.Looks.test_the_sync_of_the_begin_record"),
    ("compliance-commission: the one-shot was started and did not print COMMISSIONED_CLOSED (the Ledger did not answer, the service was stopped). Its store is no "
     "longer empty, so it refuses `EMPTY_STORE_REQUIRED` for ever. Do NOT run it again, and a Redeploy or a Restart of that deployment IS running it again: close FAIL and contact the coordinator. "
     "Before you start it: the Ledger runs and is healthy.", "test_gate5_runner2_round21_texts.Advice.test_a_commissioning_that_did_not_finish"),
    ("Ctrl-C, TERM or HUP while a step is begun, also at the typed question of a close: close the terminal only when no command runs.",
     "test_gate5_runner2_round21_texts.Lost.test_ctrl_c_at_the_question_of_a_close"),
    ("Compliance ran past config.load, or `railway config apply` was used, and you typed that it is so. The guard file alone ends nothing: what it says is recorded (`guard-doubt-<n>.json`), shown and asked back; any other answer refuses, and a wrong file is corrected.", "test_gate5_runner2_round20_ends.GuardText.test_each_kind_of_file"),
    ("A file of the run (the manifest, a record), its directory (`RUN_DIR_MISSING`), the registry of used evidence or an item of the run in the key store (`KEYSTORE_ITEM_MISSING`: the "
     "keychain was reset, or this is another Mac or another user: then go to the first) is damaged or gone. Nothing is ended by it: every "
     "command refuses. Put nothing back and take nothing away, and contact the coordinator: only with the exact files can the run go on. `stop` stops the run all the same.",
     "test_gate5_runner2_round19_stop.Table.test_damage_is_no_stop"),
    ("control-activation or schedule-activation is not closed 60 minutes before the first due (11:00 UTC on the day after closed-configuration, Los Angeles "
     "date): both must be closed by 10:00 UTC, 02:00 in Los Angeles in winter, 03:00 in summer. The wait after a command that ran while the Mac's clock was ahead "
     "(`CLOCK_IS_BEHIND_THE_LAST_RECORD`) can bring this about, and row 9 too: the screen says what it leaves. From then on secret-provision and compliance-commission, which start only once, are not begun any more in this run, every other begin "
     "says that the run cannot be completed, and `status` shows `too_late`.", "test_gate5_runner2_round21_texts.Lost.test_the_hour_before_the_first_due"),
    ("More than 6 hours pass between the last full comparison (baseline, then new-resources) and closed-configuration.",
     "test_gate5_runner2_round21_texts.Lost.test_the_six_hours"),
    ("The keychain, or the Mac, is put back from a backup after secret-provision or compliance-commission was begun (`ONE_TIME_LATCH_LOST`), or the record of that step is gone "
     "(`ONE_TIME_STEP_WAS_BEGUN_ITS_RECORD_IS_GONE`; also when a begin that was cut off before its record left no prepared bytes): the step can never start again, in any run. Look on Railway "
     "first, then contact the coordinator. The runner itself never removes those bytes (`.new-...`) while the step has no record, also not after a disk that gave no answer; do not remove them either.", "test_gate5_runner2_round22_proof.Once.test_after_go_whatever_is_put_back"),
    ("A command is killed while the keychain waits for an answer, the same command is given again and passes, and only then does the first one's write reach the keychain "
     "(`CHAIN_HEAD_MISMATCH`, \"it names another writing\"). The files are right, the key store is not, and the runner never corrects it. So, after a kill: if macOS still asks for the "
     "keychain password, press Cancel there before you give any command.", "test_gate5_runner2_round23f_old_head.OldWrite.test_it_lands_after_the_next_command"),
    ("At capacity a store holds: too large, too many files, or not enough free space for a backup (`CAPACITY_HOLD:<store>:<reason>`). Nothing is ended, but the step cannot be closed as long as it is "
     "so, and there is no way out for you: a volume that was enlarged refuses every later export of the plan (`VOLUME_FACTS`, 5000 MB) and cannot be made smaller again. The freeze cannot see it: an export "
     "shows the size of a volume, not how full it is. So look at the free space of the five volumes on Railway before the freeze.",
     "test_gate5_runner2_round25_state.Orders.test_a_volume_is_never_enlarged"),
)

# Round 22 (audit i): the causes that end a run (sitting_runner.ENDS) that no person asked for -> the rows that name them, and the rows nothing in the code ends:
# the run cannot go on by itself. test_gate5_runner2_round22_state compares both ways.
CAUSES = {"RECORD_UNCERTAIN": (1, 2), "WRITER_UNFINISHED": (3,), "SIGNAL": (1, 5), "RAILWAY_CONFIG_APPLY_USED": (6,), "COMPLIANCE_STARTED_PAST_CONFIG_LOAD": (6,)}
ASKED_FOR = ("STOP_SEEN", "STOP_COMMAND", "OPERATOR_FAIL", "SITTING1_STOPPED")
NO_CAUSE = (4, 7, 8, 9, 10, 11, 12)


def listed():
    return "".join(textwrap.fill("%d. %s" % (i + 1, what), 140, subsequent_indent="   ", break_long_words=False, break_on_hyphens=False) + "\n" for i, (what, _) in enumerate(LOST_RUNS))


def written():
    text = CHECKLIST.read_text()
    return text[text.index(BEGIN) + len(BEGIN):text.index(END)]


if __name__ == "__main__":
    old = CHECKLIST.read_text()
    CHECKLIST.write_text(old[:old.index(BEGIN) + len(BEGIN)] + listed() + old[old.index(END):])
    sys.stdout.write(listed())
