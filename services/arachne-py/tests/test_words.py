from arachne.extract import extract
from arachne.words import main_text


def beside(ours, theirs):
    return main_text(*(extract(h.encode(), "http://shop.test/", {}) for h in (ours, theirs)))


def test_what_is_around_the_main_part_does_not_count():
    got = beside("<header>a</header><main>x y</main><footer>1</footer>",
                 "<header>b</header><main>x y</main><p>stray</p>")
    assert (got["differs"], got["basis"], got["similarity"]) == (False, "LANDMARK", 1.0)


def test_a_page_without_a_main_landmark_is_read_outside_the_parts_it_marks():
    got = beside("<nav>one</nav><div>x y</div>", "<nav>two</nav><div>x z</div>")
    assert (got["basis"], got["similarity"]) == ("REST", 0.5)
    assert (got["only_crawler"], got["only_browser"]) == (["x y"], ["x z"])


def test_when_only_one_side_marks_its_main_part_both_are_read_the_same_way():
    got = beside("<main>x y</main><p>more</p>", "<div>x y</div><p>more</p>")
    assert (got["differs"], got["basis"], got["words_crawler"]) == (False, "REST", 3)


def test_a_block_that_only_the_browser_gets_is_a_difference_and_one_said_twice_too():
    assert beside("<main><p>a</p></main>", "<main><p>a</p><p>b</p></main>")["only_browser"] == ["b"]
    assert beside("<main><p>a</p></main>", "<main><p>a</p><p>a</p></main>")["differs"] is True


def test_what_is_shown_is_bounded_and_two_empty_pages_are_alike():
    long = "<main>" + "".join(f"<p>{i} {'w' * 500}</p>" for i in range(30)) + "</main>"
    got = beside(long, "<main><p>x</p></main>")
    assert len(got["only_crawler"]) == 10 and {len(t) for t in got["only_crawler"]} == {200}
    assert got["words_crawler"] == 60 and got["similarity"] == 0.0
    assert beside("", "")["differs"] is False and beside("", "")["similarity"] == 1.0
