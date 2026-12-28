import json

import pytest

from nexus.core.errors import ValidationFailedError
from nexus.domain.hitl import (
    ASK_HUMAN_SCHEMA,
    AnswerRules,
    answer_rules,
    approve_all_policy,
    ask_human_problems,
    auto_approves,
    check_answer,
    read_agent_question,
    read_agent_questions,
    redact_arguments,
    redact_result,
    step_answer,
    validate_policy,
)


@pytest.mark.parametrize(
    "policy,effect,expected",
    [
        ({"mode": "ask"}, "read", False),
        ({"mode": "ask"}, "external", False),
        ({"mode": "approve_all"}, "external", True),
        ({"mode": "approve_all"}, "write_workspace", True),
        ({"mode": "approve_all"}, "destructive", False),  # never auto-approved
        ({"mode": "approve_all"}, None, False),  # tool unknown/renamed: a human decides
    ],
)
def test_auto_approval_matrix(policy, effect, expected):
    # a policy the starter chose covers calls with their own account exactly as it covers any other
    assert auto_approves(policy, effect, starters_account=False) is expected
    assert auto_approves(policy, effect, starters_account=True) is expected


def test_approve_all_granted_by_someone_else_never_covers_the_starters_account():
    others = approve_all_policy({"mode": "ask"}, actor="someone", by_starter=False)
    assert auto_approves(others, "external", starters_account=False) is True
    assert auto_approves(others, "external", starters_account=True) is False
    with pytest.raises(ValidationFailedError):  # nobody can ask for such a policy, or for its opposite
        validate_policy(others)
    starters = approve_all_policy(others, actor="starter", by_starter=True)
    assert starters == {"mode": "approve_all"}
    # once the starter has given it, someone else's later "approve all" does not take it away
    assert approve_all_policy(starters, actor="someone", by_starter=False) == starters
    assert approve_all_policy(None, actor="starter", by_starter=True) == starters


@pytest.mark.parametrize("bad", [{}, {"mode": "x"}, {"mode": "ask", "extra": 1}, {"mode": None}])
def test_policy_validation_is_strict(bad):
    with pytest.raises(ValidationFailedError):
        validate_policy(bad)
    assert validate_policy(None) == {"mode": "ask"}


def test_redaction_masks_credentials_at_any_depth_and_bounds_everything():
    out = redact_arguments(
        {
            "to": "bob",
            "API_KEY": "sk-1",
            "nested": {"password": "p", "ok": [1, {"Authorization": "Bearer x"}]},
            "long": "x" * 5000,
            "many": list(range(500)),
        }
    )
    assert out["API_KEY"] == "***" and out["nested"]["password"] == "***" and out["nested"]["ok"][1]["Authorization"] == "***"
    assert len(out["long"]) < 2100 and out["long"].endswith("[truncated]") and len(out["many"]) == 50 and out["to"] == "bob"
    deep: dict = {}
    cur = deep
    for _ in range(30):
        cur["a"] = {}
        cur = cur["a"]
    assert "[too deep]" in str(redact_arguments(deep))


def test_a_question_keeps_selection_settings_only_when_they_mean_something():
    free = read_agent_question({"question": "Notes?", "allowMultiple": True, "maxSelections": 3})
    assert (free.options, free.details) == (None, {"context": None, "allowMultiple": False, "maxSelections": None})
    single = read_agent_question({"question": "Which?", "options": ["a", "b"], "maxSelections": 2})
    assert single.details["maxSelections"] is None
    clamped = read_agent_question({"question": "Which?", "options": ["a", "b"], "allowMultiple": True, "maxSelections": 9})
    assert clamped.details == {"context": None, "allowMultiple": True, "maxSelections": 2}
    assert ask_human_problems("not an object") and ask_human_problems({"question": "ok"}) == []


def test_who_asked_decides_whether_text_may_go_with_the_options():
    assert answer_rules("ask_human", ["a", "b"], {"allowMultiple": True, "maxSelections": 2}) == AnswerRules(
        ["a", "b"], True, 2, True
    )
    assert answer_rules(None, ["a", "b"], None) == AnswerRules(["a", "b"], allow_text=False)  # a workflow step
    assert answer_rules(None, None, None).allow_text


@pytest.mark.parametrize(
    "rules,selected,response",
    [
        (AnswerRules(), [], None),
        (AnswerRules(), ["a"], None),  # nothing was offered
        (AnswerRules(["a", "b"]), ["a", "b"], None),  # single choice
        (AnswerRules(["a", "b"]), "a", None),  # not a list
        (AnswerRules(["a", "b", "c"], True, 2), ["a", "b", "c"], None),
        (AnswerRules(["a", "b"], allow_text=False), ["a"], "why"),
    ],
)
def test_unacceptable_answers_are_refused(rules, selected, response):
    with pytest.raises(ValueError):
        check_answer(rules, selected, response)


def test_an_accepted_answer_is_stored_in_the_offered_order_and_blank_text_is_dropped():
    rules = AnswerRules(["a", "b", "c"], allow_multiple=True)
    stored = check_answer(rules, ["c", "a"], "   ")
    assert stored == {"selectedOptions": ["a", "c"], "response": None}
    assert step_answer(stored) == "a" and step_answer({"selectedOptions": [], "response": "typed"}) == "typed"


def test_one_call_holds_any_number_of_questions():
    many = {"questions": [{"question": f"q{n}", "options": None} for n in range(200)]}
    assert ask_human_problems(many) == []
    assert [q.question for q in read_agent_questions(many)] == [f"q{n}" for n in range(200)]
    assert [q.question for q in read_agent_questions({"question": "alone"})] == ["alone"]  # the single-question form
    assert "maxItems" not in ASK_HUMAN_SCHEMA["properties"]["questions"]


def test_a_json_result_is_shown_with_credential_looking_values_masked():
    assert json.loads(redact_result('{"items": [{"access_token": "abc", "name": "x"}]}')) == {
        "items": [{"access_token": "***", "name": "x"}]
    }
    assert redact_result('{"name":  "x"}') == '{"name":  "x"}'  # nothing to mask: left exactly as it came
    assert redact_result("plain text") == "plain text"
