"""The questions of an Ashby form as the helper extension reads it (#258).

Ashby publishes no question list, so the form itself is the only source. The app never
opens these forms; the extension does, in the owner's own browser. Each of the
employer's questions has a random id: only Ashby's own fields have fixed names.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from answers.matching import classify_category
from answers.models import FIELD_KEY_MAP, Category, FieldType, Option, Question, normalise_question
from applyflow.models import PrepareRequest, QueueItem
from applyflow.preparers._common import BasePreparer, Field

_SYSTEM = "_systemfield"
# Ashby's own fields whose answer is stored under another name. The whole name is one
# field; answers/coverage.py puts it together.
_NAMES = {"_systemfield_email": "email", "_systemfield_resume": "resume",
          "_systemfield_location": "location"}
_TYPES = {
    "text": FieldType.TEXT, "long_text": FieldType.LONG_TEXT, "file": FieldType.FILE,
    "select": FieldType.SINGLE_SELECT, "checkbox_group": FieldType.MULTI_SELECT,
}
_PHONE = frozenset({"phone", "phone number", "mobile", "mobile number", "mobile phone",
                    "cell phone", "telephone"})


class AshbyForm(BasePreparer):
    def form_urls(self, item: QueueItem) -> list[str]:
        return [f"https://jobs.ashbyhq.com/{quote(item.board_id, safe='')}/"
                f"{quote(item.external_id, safe='')}/application"]

    def _question(self, dom: dict[str, Any], known: dict[str, Question]) -> Question:
        name = _NAMES.get(dom["id"], dom["id"])
        if dom["type"] == "tel" and normalise_question(dom["label"]) in _PHONE:
            name = "phone"
        declared = Category.DEMOGRAPHIC if dom["demographic"] else Category.GENERAL
        kind = FieldType.TEXT if dom["type"] == "place" else _TYPES.get(
            dom["kind"], FieldType.UNSUPPORTED)
        return Question(
            field_name=name, label=dom["label"] or name, field_type=kind,
            required=bool(dom["required"]),
            category=classify_category(dom["label"], dom["description"], declared),
            options=tuple(Option(o["label"], o["label"]) for o in dom["options"]),
            description=dom["description"],
            section="demographic" if dom["demographic"] else "questions")

    def wanted_boxes(self, item: Field, request: PrepareRequest, listed: Question | None,
                     labels: list[str]) -> list[str]:
        if len(labels) == 1:
            # A single box is an attestation, whatever its label says.
            item.question = self._with_options(item.question, labels, listed)
            return labels if self._approved_legal(item, request, listed, labels) else []
        return super().wanted_boxes(item, request, listed, labels)

    @staticmethod
    def _is_own(item: Field, known: dict[str, Question]) -> bool:
        """A question of the employer's, with an answer that can serve its other jobs."""
        name = item.question.field_name
        return (not name.startswith(_SYSTEM) and name not in FIELD_KEY_MAP
                and item.dom["type"] != "place" and not item.dom["demographic"]
                and item.dom["kind"] in ("text", "long_text", "select", "checkbox_group"))
