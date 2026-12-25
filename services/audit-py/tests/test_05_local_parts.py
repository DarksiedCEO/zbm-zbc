"""The seam to lane D's two parts: missing, refused and cannot say are three answers."""

import pytest
from local_parts import LocalFiles
from ports import No, Silent


class CannotSay(Exception):
    pass


class Refusal(Exception):
    pass


class Target:
    answer: object = None

    def _do(self, *a):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    put = get = delete_job = jobs = left = trim_job = _do


CALLS = [
    ("put", ("aj", "result", b"x")),
    ("get", ("aj", "result", "s")),
    ("delete_job", ("aj",)),
    ("jobs", ()),
    ("left", ("aj",)),
    ("trim_job", ("aj", "report", "s")),
]


@pytest.mark.parametrize("name,args", CALLS)
def test_three_answers(name, args):
    t = Target()
    call = getattr(LocalFiles(t, CannotSay, Refusal), name)
    t.answer = CannotSay("/a/private/path")
    with pytest.raises(Silent) as s:
        call(*args)
    assert "private" not in repr(s.value)
    t.answer = Refusal("something private")
    with pytest.raises(No) as n:
        call(*args)
    assert "private" not in repr(n.value)
    t.answer = ValueError("a programming error is not an answer")
    with pytest.raises(ValueError):
        call(*args)


def test_a_missing_file_is_a_no():
    with pytest.raises(No, match="FILE_GONE"):
        LocalFiles(Target(), CannotSay, Refusal).get("aj", "result", "s")
