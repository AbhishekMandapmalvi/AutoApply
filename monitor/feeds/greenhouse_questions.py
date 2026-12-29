"""Read one Greenhouse posting's question list from the public job board feed (SAD 5.5).

A response that cannot be read completely raises ``FeedFormatError``: a partial
list would let a required question go unnoticed.
"""

from __future__ import annotations

import html
import logging
import re
from typing import Any
from urllib.parse import quote

from answers.models import Category, FieldType, Option, Question, QuestionSet
from core.request_guard import RequestGuard
from monitor.models import FeedFormatError

logger = logging.getLogger(__name__)

API = "https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job}?questions=true"

_TYPES = {
    "input_text": FieldType.TEXT,
    "textarea": FieldType.LONG_TEXT,
    "multi_value_single_select": FieldType.SINGLE_SELECT,
    "multi_value_multi_select": FieldType.MULTI_SELECT,
    "input_file": FieldType.FILE,
}
_HIDDEN = "input_hidden"
_BREAKS = re.compile(r"<\s*(?:br|/p|/div|/li|/h[1-6]|/tr)\b[^>]*>", re.IGNORECASE)
_TAGS = re.compile(r"<!--.*?-->|</?[a-zA-Z][^>]*>", re.DOTALL)


def _plain(value: Any) -> str:
    """Feed HTML (often entity-escaped) as plain text, one line per block."""
    if not isinstance(value, str):
        return ""
    text = _BREAKS.sub("\n", html.unescape(value))
    text = html.unescape(_TAGS.sub("", text))
    lines = (" ".join(line.split()) for line in text.split("\n"))
    return "\n".join(line for line in lines if line)


def _list(value: Any, what: str) -> list:
    """A section that may be null or absent."""
    if value is None:
        return []
    if not isinstance(value, list):
        raise FeedFormatError(f"{what} is not a list")
    return value


def _object(value: Any, what: str) -> dict:
    if not isinstance(value, dict):
        raise FeedFormatError(f"{what} is not an object")
    return value


def _options(values: Any, key: str) -> tuple[Option, ...]:
    options = []
    for item in _list(values, "options"):
        entry = _object(item, "option")
        if "label" not in entry or entry.get(key) is None:
            raise FeedFormatError("option without label or value")
        options.append(Option(label=_plain(str(entry["label"])), value=str(entry[key])))
    return tuple(options)


def _label(entry: dict) -> str:
    label = _plain(entry.get("label"))
    if not label:
        raise FeedFormatError("question without a label")
    return " ".join(label.split())


def _question(entry: Any, section: str, category: Category) -> Question | None:
    """One ``Question`` per entry, or None when every field of it is hidden."""
    entry = _object(entry, "question")
    fields = [_object(f, "field") for f in _list(entry.get("fields"), "fields")]
    if not fields:
        raise FeedFormatError("question without fields")
    visible = [f for f in fields if f.get("type") != _HIDDEN]
    if not visible:
        return None
    chosen = next((f for f in visible if f.get("type") == "input_file"), visible[0])
    name = chosen.get("name")
    if not isinstance(name, str) or not name:
        raise FeedFormatError("field without a name")
    return Question(
        field_name=name,
        label=_label(entry),
        field_type=_TYPES.get(str(chosen.get("type")), FieldType.UNSUPPORTED),
        required=bool(entry.get("required")),
        category=category,
        options=_options(chosen.get("values"), "value"),
        description=_plain(entry.get("description")),
        section=section,
    )


def _demographic(entry: Any) -> Question | None:
    """Documented shape of a demographic question: ``id``, ``type``,
    ``answer_options``. No saved real response has one yet."""
    entry = _object(entry, "demographic question")
    if entry.get("id") is None:
        raise FeedFormatError("demographic question without an id")
    if entry.get("type") == _HIDDEN:
        return None
    return Question(
        field_name=str(entry["id"]),
        label=_label(entry),
        field_type=_TYPES.get(str(entry.get("type")), FieldType.UNSUPPORTED),
        required=bool(entry.get("required")),
        category=Category.DEMOGRAPHIC,
        options=_options(entry.get("answer_options"), "id"),
        description=_plain(entry.get("description")),
        section="demographic",
    )


def parse_questions(data: Any, board_id: str, posting_id: str) -> QuestionSet:
    """The question contract for one posting response."""
    data = _object(data, "response")
    if str(data.get("id")) != str(posting_id):
        raise FeedFormatError("response is not the requested posting")

    found: list[Question | None] = []
    for entry in _list(data.get("questions"), "questions"):
        found.append(_question(entry, "questions", Category.GENERAL))
    for entry in _list(data.get("location_questions"), "location_questions"):
        found.append(_question(entry, "location", Category.GENERAL))
    for block in _list(data.get("compliance"), "compliance"):
        for entry in _list(_object(block, "compliance block").get("questions"), "compliance"):
            found.append(_question(entry, "compliance", Category.DEMOGRAPHIC))
    demographic = data.get("demographic_questions")
    if demographic is not None:
        section = _object(demographic, "demographic_questions")
        for entry in _list(section.get("questions"), "demographic_questions"):
            found.append(_demographic(entry))
    # The form asks for education outside the question list. It cannot be filled
    # from here, so it is reported as a field the owner has to see.
    if data.get("education") == "education_required":
        found.append(Question(field_name="education", label="Education",
                              field_type=FieldType.UNSUPPORTED, required=True))

    questions = tuple(q for q in found if q is not None)
    names = [q.field_name for q in questions]
    if len(set(names)) != len(names):
        raise FeedFormatError("two questions share a field name")
    # ``data_compliance`` carries consent flags and no text: the preparer reads
    # the consent text on the page.
    return QuestionSet(platform="greenhouse", board_id=board_id,
                       posting_id=str(posting_id), questions=questions)


class GreenhouseQuestionReader:
    platform = "greenhouse"

    def __init__(self, guard: RequestGuard) -> None:
        self.guard = guard

    def fetch(self, board_id: str, posting_id: str) -> QuestionSet:
        """Raises ``FeedFormatError``; ``GuardError`` passes through."""
        url = API.format(board=quote(board_id, safe=""), job=quote(str(posting_id), safe=""))
        response = self.guard.get(url)
        try:
            data = response.json()
        except ValueError as e:
            raise FeedFormatError("response is not JSON") from e
        result = parse_questions(data, board_id, posting_id)
        logger.debug("Read %d questions for posting %s", len(result.questions), posting_id)
        return result


def create_question_reader(guard: RequestGuard) -> GreenhouseQuestionReader:
    return GreenhouseQuestionReader(guard)
