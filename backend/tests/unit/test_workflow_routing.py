import json

import pytest

from nexus.domain.workflow_routing import (
    MAX_DESCRIPTION_CHARS,
    Candidate,
    Choice,
    UnreadableChoiceError,
    build_prompt,
    parse_choice,
)

TWO = [Candidate("id-a", "A", "writes", ("writer: drafts text",)), Candidate("id-b", "B", "x" * 2000)]


def test_the_prompt_numbers_the_candidates_and_never_shows_their_ids():
    raw = build_prompt(TWO, "do it", ["brief.pdf"], "id-b")
    sent = json.loads(raw)
    assert [w["number"] for w in sent["workflows"]] == [1, 2]
    assert sent["workflows"][0]["agents"] == ["writer: drafts text"]
    assert len(sent["workflows"][1]["description"]) == MAX_DESCRIPTION_CHARS
    assert (sent["request"], sent["attachedFiles"], sent["previousWorkflow"]) == ("do it", ["brief.pdf"], 2)
    assert "id-a" not in raw and "id-b" not in raw


def test_a_previous_workflow_that_is_no_longer_offered_is_not_mentioned():
    assert json.loads(build_prompt(TWO, "r", [], "gone"))["previousWorkflow"] is None


@pytest.mark.parametrize(
    "reply,expected",
    [
        ('{"workflow": 2, "reason": "fits"}', Choice(1, "fits")),
        ('```json\n{"workflow": "1"}\n```', Choice(0, "")),
        ('<think>maybe {"workflow": 1}</think> {"workflow": 2, "reason": "b"}', Choice(1, "b")),
        ('Sure. {"workflow": null, "reason": "nothing fits"} Done', Choice(None, "nothing fits")),
        ('{"workflow": "none", "reason": 7}', Choice(None, "")),
    ],
)
def test_the_answer_is_read_from_whatever_surrounds_it(reply, expected):
    assert parse_choice(reply, 2) == expected


@pytest.mark.parametrize(
    "reply",
    ["", "the second one", "{}", '{"workflow": 3}', '{"workflow": 0}', '{"workflow": true}', '{"workflow": "B"}', "{broken"],
)
def test_a_reply_that_names_no_listed_workflow_is_unreadable(reply):
    with pytest.raises(UnreadableChoiceError):
        parse_choice(reply, 2)
