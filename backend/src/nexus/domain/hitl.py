"""Human-in-the-loop rules (pure)."""

import json
import re
from dataclasses import dataclass
from typing import Any

from jsonschema import Draft202012Validator

from nexus.core.errors import ValidationFailedError

APPROVAL_MODES = frozenset({"ask", "approve_all"})
NEVER_AUTO_APPROVED_EFFECTS = frozenset({"destructive"})
_SENSITIVE = re.compile(r"(password|secret|token|api[_-]?key|authorization|credential|cookie)", re.I)
MAX_DEPTH, MAX_STRING, MAX_ITEMS = 6, 2000, 50
MAX_ANSWER_CHARS = 8000
# Limits of a question, whoever asks it: an agent (`ask_human`) or a workflow `human_input` step.
MAX_QUESTION_CHARS, MAX_CONTEXT_CHARS = 2000, 2000
MIN_OPTIONS, MAX_OPTIONS, MAX_OPTION_CHARS = 2, 20, 200

# The agent-initiated question. It is built in: every agent of a run gets this function, nobody creates or maps a tool for it,
# and its name, description and schema are defined only here.
ASK_HUMAN_NAME = "ask_human"
ASK_HUMAN_DESCRIPTION = (
    "Ask the person who is running this workflow and wait for their answers. This is the only way to reach them: a question "
    "written in your reply is not delivered and nobody answers it. Use it whenever your instructions or skills say to ask the "
    "user, or when you need facts or decisions from them that your input does not hold. Put every question you need answered "
    "now into the `questions` list of ONE call: the person gets them together, answers them in one go, and the call counts as "
    "a single tool call. Do not make a separate call for each question. Ask one thing per list item, offer options when the "
    "choices are known, and keep to any limit your instructions set on questions. Leave for a later call only a question that "
    "depends on an earlier answer."
)
# One question. A call that carries these fields itself, without the list, is the earlier single-question form: it is still
# accepted, so a run paused on such a call can resume.
QUESTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "question": {"type": "string", "minLength": 1, "maxLength": MAX_QUESTION_CHARS, "description": "What to ask the person."},
        "context": {
            "type": "string",
            "maxLength": MAX_CONTEXT_CHARS,
            "description": "Optional: why you are asking, or what the person needs to know to answer.",
        },
        "options": {
            "type": "array",
            "items": {"type": "string", "minLength": 1, "maxLength": MAX_OPTION_CHARS},
            "minItems": MIN_OPTIONS,
            "maxItems": MAX_OPTIONS,
            "uniqueItems": True,
            "description": "Optional suggested answers. The person picks from them, writes their own answer, or does both.",
        },
        "allowMultiple": {"type": "boolean", "description": "Set to true when the person may pick more than one option."},
        "maxSelections": {
            "type": "integer",
            "minimum": 1,
            "maximum": MAX_OPTIONS,
            "description": "Optional, with allowMultiple: the most options the person may pick.",
        },
    },
    "required": ["question"],
    "additionalProperties": False,
}
# What the model is offered. It deliberately names neither `required` nor `additionalProperties` at the top: MAF checks those
# again when a paused call is resumed, and would refuse the single-question form. `ask_human_problems` is the strict check.
ASK_HUMAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "questions": {
            "type": "array",
            "items": QUESTION_SCHEMA,
            "minItems": 1,
            "description": "Every question to ask now, in the order the person should see them.",
        }
    },
}
_SINGLE_VALIDATOR = Draft202012Validator(QUESTION_SCHEMA)
_LIST_VALIDATOR = Draft202012Validator({**ASK_HUMAN_SCHEMA, "required": ["questions"], "additionalProperties": False})


def _has_control_chars(value: str) -> bool:
    """NUL cannot even be stored (jsonb); the rest is terminal/escape noise."""
    return any((ord(c) < 32 and c not in "\n\r\t") or c == "\x7f" for c in value)


def _given(arguments: Any) -> Any:
    """Some models send null for an argument they leave out."""
    return {k: v for k, v in arguments.items() if v is not None} if isinstance(arguments, dict) else arguments


def is_question_list(arguments: Any) -> bool:
    return isinstance(arguments, dict) and arguments.get("questions") is not None


def _read_call(arguments: Any) -> Any:
    """The call without the nulls, at the top and in every listed question."""
    given = _given(arguments)
    if is_question_list(given) and isinstance(given["questions"], list):
        return {**given, "questions": [_given(item) for item in given["questions"]]}
    return given


def _listed(given: dict[str, Any]) -> list[dict[str, Any]]:
    return given["questions"] if is_question_list(given) else [given]


def ask_human_problems(arguments: Any) -> list[str]:
    """Validates the MODEL's arguments (untrusted): a list of questions, or the single-question form. Empty list = valid.
    One bad question refuses the whole call: the person is never shown part of it."""
    given = _read_call(arguments)
    validator = _LIST_VALIDATOR if is_question_list(given) else _SINGLE_VALIDATOR
    problems = [
        f"{'.'.join(str(part) for part in e.path) or 'arguments'}: fails '{e.validator}'" for e in validator.iter_errors(given)
    ]
    if problems:
        return problems
    for item in _listed(given):
        options = item.get("options") or []
        if any(not value.strip() for value in (item["question"], *options)):
            problems.append("question and options must not be blank")
        if any(_has_control_chars(value) for value in (item["question"], item.get("context", ""), *options)):
            problems.append("control characters are not allowed")
    return problems


@dataclass(frozen=True)
class AgentQuestion:
    """A question as it is stored: `details` is kept with the request and read back by `answer_rules`."""

    question: str
    options: list[str] | None
    details: dict[str, Any]


def read_agent_questions(arguments: dict[str, Any]) -> list[AgentQuestion]:
    """Every question of one call, in order. `arguments` must have passed `ask_human_problems`."""
    return [read_agent_question(item) for item in _listed(_read_call(arguments))]


def read_agent_question(arguments: dict[str, Any]) -> AgentQuestion:
    """One question. Selection settings only mean something with options."""
    given = _given(arguments)
    options = given.get("options")
    multiple = bool(options) and given.get("allowMultiple", False)
    limit = given.get("maxSelections") if multiple else None
    return AgentQuestion(
        given["question"],
        options,
        {
            "context": given.get("context", "").strip() or None,
            "allowMultiple": multiple,
            "maxSelections": None if limit is None else min(int(limit), len(options)),
        },
    )


@dataclass(frozen=True)
class AnswerRules:
    """What an answer to one question may hold."""

    options: list[str] | None = None
    allow_multiple: bool = False
    max_selections: int | None = None
    allow_text: bool = True


def step_rules(options: list[str] | None) -> AnswerRules:
    """A workflow `human_input` step: with options the answer is exactly one of them (a router may branch on it)."""
    return AnswerRules(options, allow_text=options is None)


def answer_rules(tool_name: str | None, options: list[str] | None, details: dict[str, Any] | None) -> AnswerRules:
    """The rules of a stored input request. Only an agent's question carries a tool name."""
    if tool_name is None:
        return step_rules(options)
    stored = details or {}
    return AnswerRules(options, bool(stored.get("allowMultiple")), stored.get("maxSelections"))


def check_answer(rules: AnswerRules, selected_options: Any, response: Any) -> dict[str, Any]:
    """Single place that decides whether a person's answer is acceptable (used by the API and again by the workflow step).
    Returns it as it is stored: the picked options in the order they were offered, and the text (None when there is none)."""
    picked = selected_options
    if not isinstance(picked, list) or not all(isinstance(o, str) for o in picked) or len(set(picked)) != len(picked):
        raise ValueError("selectedOptions must be a list of distinct strings")
    offered = rules.options or []
    if any(o not in offered for o in picked):
        raise ValueError("every selected option must be exactly one of the offered options")
    limit = (rules.max_selections or len(offered)) if rules.allow_multiple else 1
    if len(picked) > limit:
        raise ValueError(f"at most {limit} option(s) may be selected")
    if response is not None:
        if not isinstance(response, str) or len(response) > MAX_ANSWER_CHARS:
            raise ValueError(f"response must be text of at most {MAX_ANSWER_CHARS} characters")
        if _has_control_chars(response):
            raise ValueError("response must not contain control characters")
        if not response.strip():
            response = None
    if response is not None and not rules.allow_text:
        raise ValueError("this question takes one of the offered options only")
    if not picked and response is None:
        raise ValueError("an answer needs a selected option or some text")
    return {"selectedOptions": [o for o in offered if o in picked], "response": response}


def step_answer(answer: dict[str, Any]) -> str:
    """The one value a `human_input` step writes to workflow state: the picked option, else the text."""
    picked = answer.get("selectedOptions") or []
    return picked[0] if picked else str(answer.get("response") or "")


def check_step_answer(options: list[str] | None, value: Any) -> str:
    """The workflow step checks the value again when it resumes."""
    check_answer(step_rules(options), [value] if options else [], None if options else value)
    return value


def validate_policy(policy: dict[str, Any] | None) -> dict[str, Any]:
    p = policy if policy is not None else {"mode": "ask"}  # only an ABSENT policy defaults; {} is invalid
    if set(p) - {"mode"} or p.get("mode") not in APPROVAL_MODES:
        raise ValidationFailedError(f"approvalPolicy must be {{mode: one of {sorted(APPROVAL_MODES)}}}")
    return p


# Kept on a stored run policy that someone other than the run's starter granted. No request can set it (`validate_policy`).
_GRANTED_BY = "grantedBy"


def approve_all_policy(current: dict[str, Any] | None, *, actor: str, by_starter: bool) -> dict[str, Any]:
    """The run's policy once someone chooses "approve all" while it waits. Granted by anyone but the starter it never covers a
    call that acts with the starter's own account, and it never takes that cover away once the starter has given it."""
    starter_gave = current is not None and current.get("mode") == "approve_all" and _GRANTED_BY not in current
    return {"mode": "approve_all"} if by_starter or starter_gave else {"mode": "approve_all", _GRANTED_BY: actor}


def auto_approves(policy: dict[str, Any], effect: str | None, *, starters_account: bool) -> bool:
    """`approve_all` was granted explicitly, at submission or with a decision while the run waits, by someone holding
    run:approve. Destructive tools are NEVER auto-approved, and an unknown effect (tool missing/renamed) is not
    auto-approved either. A call that acts with the starter's own account needs the starter's own grant."""
    if starters_account and _GRANTED_BY in policy:
        return False
    return policy.get("mode") == "approve_all" and effect is not None and effect not in NEVER_AUTO_APPROVED_EFFECTS


def redact_arguments(value: Any, depth: int = 0) -> Any:
    """What an approver sees: the model's tool arguments with credential-looking values masked and everything bounded."""
    if depth > MAX_DEPTH:
        return "[too deep]"
    if isinstance(value, dict):
        return {
            str(k)[:100]: ("***" if _SENSITIVE.search(str(k)) else redact_arguments(v, depth + 1))
            for k, v in list(value.items())[:MAX_ITEMS]
        }
    if isinstance(value, list):
        return [redact_arguments(v, depth + 1) for v in value[:MAX_ITEMS]]
    if isinstance(value, str):
        return value[:MAX_STRING] + ("…[truncated]" if len(value) > MAX_STRING else "")
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:200]


def _mask_keys(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: "***" if _SENSITIVE.search(str(k)) else _mask_keys(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_mask_keys(v) for v in value]
    return value


def redact_result(content: str) -> str:
    """A tool's result as people see it: values under credential-looking keys of a JSON result are masked. Unlike arguments
    nothing is cut here (the journal's own size limit applies), and a result that is not JSON is shown as it is."""
    try:
        value = json.loads(content)
        masked = _mask_keys(value)
    except ValueError:
        return content
    except RecursionError:
        return "[nested too deeply to show]"
    return content if masked == value else json.dumps(masked, ensure_ascii=False)
