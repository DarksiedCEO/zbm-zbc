"""The desk's private files when somebody, or a broken disk, has changed the folder: a link in place of a file, of a
kind's folder or of an order's folder; bytes that were changed; names that are no names. Nothing outside the folder is
ever read, changed or deleted, and nothing that is not what was written is handed out. All of it in ``tmp_path``."""

import hashlib
import os

import pytest
from kept_files import CannotSay, KeptFiles, Refusal
from standins import World, order

JOB, OTHER = "aj-" + "1" * 32, "aj-" + "2" * 32


@pytest.fixture
def there(tmp_path):
    """A store with one report, and a folder outside of it that must stay as it is."""
    out = tmp_path / "outside"
    (out / "report").mkdir(parents=True)
    (out / "report" / "precious").write_bytes(b"precious")
    kept = KeptFiles(tmp_path / "kept")
    sha = kept.put(JOB, "report", b"one")
    yield kept, sha, tmp_path / "kept" / "jobs", out
    assert (out / "report" / "precious").read_bytes() == b"precious" and len(list(out.rglob("*"))) == 2
    kept.close()


def in_place_of(path, target):
    aside = path.with_name("aside")
    path.rename(aside)
    if aside.is_dir():
        for p in sorted(aside.rglob("*"), reverse=True):
            p.rmdir() if p.is_dir() else p.unlink()
        aside.rmdir()
    else:
        aside.unlink()
    path.symlink_to(target)


def test_a_link_in_place_of_a_file_is_not_followed(there):
    kept, sha, jobs, out = there
    in_place_of(jobs / JOB / "report" / sha, out / "report" / "precious")
    with pytest.raises(CannotSay):
        kept.get(JOB, "report", sha)
    assert kept.left(JOB) == {("report", sha)}  # it is seen, so a wiped order is not said to be clean
    assert (
        kept.put(JOB, "report", b"one") == sha and kept.get(JOB, "report", sha) == b"one"
    )  # the good bytes replace it


@pytest.mark.parametrize("what", ["the order's folder", "the kind's folder"])
def test_a_link_in_place_of_a_folder_loses_nothing_outside(there, what):
    kept, sha, jobs, out = there
    if what == "the order's folder":
        in_place_of(jobs / JOB, out)
    else:
        in_place_of(jobs / JOB / "report", out / "report")
    assert kept.jobs() == {JOB} and kept.left(JOB) != set()
    for ask in (lambda: kept.put(JOB, "report", b"two"), lambda: kept.trim_job(JOB, "report", sha)):
        try:
            ask()
        except CannotSay:
            pass
    assert kept.delete_job(JOB) is True and kept.jobs() == set() and kept.left(JOB) == set()
    assert kept.put(JOB, "report", b"one") == sha and kept.get(JOB, "report", sha) == b"one"


def test_a_delete_that_stopped_at_a_link_is_finished_at_the_next_start(there, tmp_path):
    kept, sha, jobs, out = there
    (jobs / f".gone-{OTHER}-{'0' * 16}").symlink_to(out)
    assert kept.jobs() == {JOB, OTHER}
    kept.close()
    again = KeptFiles(tmp_path / "kept")
    assert again.jobs() == {JOB} and again.get(JOB, "report", sha) == b"one"
    again.close()


@pytest.mark.parametrize("damage", ["other bytes", "cut", "empty", "too long", "a folder", "a pipe"])
def test_a_damaged_file_is_never_handed_out(there, damage):
    kept, sha, jobs, _ = there
    path = jobs / JOB / "report" / sha
    path.unlink()
    if damage == "a folder":
        path.mkdir()
    elif damage == "a pipe":
        os.mkfifo(path)
    else:
        path.write_bytes(
            {"other bytes": b"two", "cut": b"on", "empty": b"", "too long": b"x" * (5 * 1024 * 1024 + 1)}[damage]
        )
    with pytest.raises(CannotSay):
        kept.get(JOB, "report", sha)
    assert kept.delete_job(JOB) and kept.left(JOB) == set()


ODD = [
    "../outside",
    "..",
    ".",
    "",
    "a/b",
    "/etc",
    "a\\b",
    "aj\x00",
    "aj-1\n",
    "\uff0e\uff0e",
    "aj-1 ",
    "a" * 65,
    ".gone-x",
    None,
    5,
]


@pytest.mark.parametrize("name", ODD)
def test_a_name_that_is_none_is_refused_at_every_door(there, name):
    kept, sha, _, _ = there
    for ask in (
        lambda: kept.put(name, "report", b"x"),
        lambda: kept.get(name, "report", sha),
        lambda: kept.delete_job(name),
        lambda: kept.trim_job(name, "report", sha),
        lambda: kept.left(name),
        lambda: kept.put(JOB, name, b"x"),
        lambda: kept.trim_job(JOB, name, sha),
        lambda: kept.trim_job(JOB, "report", name),
    ):
        with pytest.raises(Refusal):
            ask()
    assert kept.get(JOB, "report", sha) == b"one"


def test_an_order_whose_file_is_damaged_waits_and_is_not_guessed(tmp_path):
    w = World(tmp_path / "d")
    desk = w.desk()
    job = desk.take(order())
    (key,) = [k for k in w.kept if k[1] == "order"]
    assert key[2] == hashlib.sha256(w.kept[key]).hexdigest()
    w.kept[key] = b"{}"
    desk.tick()
    assert desk.book.jobs[job].state == "TAKEN" and w.sent == {}
