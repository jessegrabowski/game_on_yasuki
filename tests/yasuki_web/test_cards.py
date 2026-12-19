from yasuki_web.cards import _keywords_by_revision


def test_a_revision_without_keywords_carries_the_newest_earlier_list():
    revisions = [{"keywords": ["Mine", "Iron"]}, {"keywords": None}, {"keywords": ["Mine"]}]

    assert _keywords_by_revision(revisions) == [["Mine", "Iron"], ["Mine", "Iron"], ["Mine"]]
