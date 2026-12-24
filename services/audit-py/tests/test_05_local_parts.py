"""The seam to lane D's two parts: missing, refused and cannot say are three answers."""

import pytest
from local_parts import LocalFiles, LocalLinks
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

    put = get = delete_job = mint = publish = revoke = forget = _do


CALLS = [
    ("files", "put", ("aj", "result", b"x")),
    ("files", "get", ("aj", "result", "s")),
    ("files", "delete_job", ("aj",)),
    ("links", "mint", ()),
    ("links", "publish", ("t", "aj", "s", "2027-01-01T00:00:00Z")),
    ("links", "revoke", ("aj",)),
    ("links", "forget", ("aj",)),
]


@pytest.mark.parametrize("part,name,args", CALLS)
def test_three_answers(part, name, args):
    t = Target()
    call = getattr({"files": LocalFiles, "links": LocalLinks}[part](t, CannotSay, Refusal), name)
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
