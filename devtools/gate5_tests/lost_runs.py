"""Round 21 (J3, J6, J7, J13, J22): every way a run can still be lost, in one place. docs/deploy/gate5-sitting-checklist.md has this list, written from
here (python3 devtools/gate5_tests/lost_runs.py); test_gate5_runner2_round21_texts compares them, and each row names the test that shows it."""
import sys
import textwrap
from pathlib import Path

CHECKLIST = Path(__file__).resolve().parents[2] / "docs/deploy/gate5-sitting-checklist.md"
BEGIN, END = "<!-- lost runs: begin -->\n", "<!-- lost runs: end -->\n"
LOST_RUNS = (  # (what happens, the test that shows it)
    ("A kill, Ctrl-C, TERM, HUP, a power cut or a full disk in the instant between a record's key-store head and its file.",
     "test_gate5_runner2_round21_looks.OneFault.test_secret_provision"),
    ("The key store takes that head, does not say so, and does not show it when asked four more times over 3.5 seconds (all within 30 seconds).",
     "test_gate5_runner2_round20_ends.HeadAnswer.test_with_and_without_an_answer"),
    ("secret-provision: anything that ends the writer after GO before it is done; or, between its record and GO (a few milliseconds), a kill, a run directory "
     "that cannot be looked at for 2 seconds, or a directory sync that fails four times in 3.5 seconds. The writer starts once per project, "
     "whatever happened (R6-Q1).", "test_gate5_runner2_round21_looks.Looks.test_the_sync_of_the_begin_record"),
    ("compliance-commission: the one-shot was started and did not print COMMISSIONED_CLOSED (the Ledger did not answer, the service was stopped). Its store is no "
     "longer empty, so it refuses `EMPTY_STORE_REQUIRED` for ever. Do NOT run it again: close FAIL and contact the coordinator. "
     "Before you start it: the Ledger runs and is healthy.", "test_gate5_runner2_round21_texts.Advice.test_a_commissioning_that_did_not_finish"),
    ("Ctrl-C, TERM or HUP while a step is begun, also at the typed question of a close: close the terminal only when no command runs.",
     "test_gate5_runner2_round21_texts.Lost.test_ctrl_c_at_the_question_of_a_close"),
    ("A guard file with a fatal fact, a guard of a wrong shape, or a guard file that is no text.", "test_gate5_runner2_round20_ends.GuardText.test_each_kind_of_file"),
    ("An item of this run is gone from the key store: `KEYSTORE_ITEM_MISSING` at every command (the keychain was reset, or this is another Mac or another user: "
     "then go back to the first). `stop` still stops the run: it writes the marker and the STOP file, and says that the key store has no record of it.",
     "test_gate5_runner2_round21_texts.KeyItemGone.test_stop_works_without_it"),
    ("control-activation or schedule-activation is not closed 60 minutes before the first due (11:00 UTC on the day after closed-configuration, Los Angeles "
     "date): both must be closed by 10:00 UTC, 02:00 in Los Angeles in winter, 03:00 in summer.", "test_gate5_runner2_round21_texts.Lost.test_the_hour_before_the_first_due"),
    ("More than 6 hours pass between the last full comparison (baseline, then new-resources) and closed-configuration.",
     "test_gate5_runner2_round21_texts.Lost.test_the_six_hours"),
)


def listed():
    return "".join(textwrap.fill("%d. %s" % (i + 1, what), 140, subsequent_indent="   ", break_long_words=False, break_on_hyphens=False) + "\n" for i, (what, _) in enumerate(LOST_RUNS))


def written():
    text = CHECKLIST.read_text()
    return text[text.index(BEGIN) + len(BEGIN):text.index(END)]


if __name__ == "__main__":
    old = CHECKLIST.read_text()
    CHECKLIST.write_text(old[:old.index(BEGIN) + len(BEGIN)] + listed() + old[old.index(END):])
    sys.stdout.write(listed())
