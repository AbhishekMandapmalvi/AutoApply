"""Local API for conducting and resuming the profile interview."""

import threading
from typing import Annotated, Literal

from flask import Blueprint, abort, jsonify, request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from config.settings import get_data_dir
from core.interview import (
    CAREER_QUESTIONS,
    include_contact_topics,
    load_interview,
    record_answer,
    revise_last_answer,
    save_interview,
    start_interview,
)
from routes.assistant import current_config

interview_bp = Blueprint("interview", __name__)
_turn_lock = threading.Lock()


class InterviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    action: Literal[
        "start", "answer", "skip", "draft", "revise", "pause", "resume", "finish", "prepare", "approve"
    ]
    revision: int | None = Field(default=None, ge=0)
    answer: str = Field(default="", max_length=4500)
    draft: Annotated[str, StringConstraints(strip_whitespace=False, max_length=4500)] | None = None
    use_ai: bool = False


@interview_bp.get("/api/assistant/interview")
def get_interview():
    state = load_interview(get_data_dir())
    return jsonify(interview=state.snapshot() if state else None)


@interview_bp.post("/api/assistant/interview")
def update_interview():
    try:
        command = InterviewRequest.model_validate(request.get_json(silent=True))
    except ValidationError:
        abort(400, description="Informe uma ação válida e uma resposta de até 4.500 caracteres.")
    if not _turn_lock.acquire(blocking=False):
        abort(409, description="Aguarde a resposta da entrevista em andamento.")
    try:
        state = _update(command)
        return jsonify(interview=state.snapshot())
    finally:
        _turn_lock.release()


def _update(command):
    data_dir = get_data_dir()
    state = load_interview(data_dir)
    action = command.action

    if action == "start" and state is None:
        state = start_interview(current_config())
    elif state is None or state.revision != command.revision:
        abort(409, description="A entrevista mudou. Atualize a página para carregar a pergunta atual.")
    elif action == "draft" and state.status == "active" and state.topic and command.draft is not None:
        state.draft = command.draft
    elif action == "pause" and state.status == "active":
        if command.draft is not None:
            state.draft = command.draft
        state.status = "paused"
    elif action == "resume" and state.status in ("paused", "review", "approved") and state.topic:
        state.status = "active"
        state.prepared = False
        include_contact_topics(state, current_config())
    elif action == "finish" and state.status in ("active", "paused"):
        if state.status == "active" and command.draft is not None:
            state.draft = command.draft
        state.status = "review"
    elif action == "prepare" and state.status == "review":
        state.prepared = True
    elif action == "approve" and state.status in ("review", "approved"):
        if state.status == "review" and not state.prepared:
            abort(409, description="Confirme e salve a revisão do perfil antes de aprovar.")
        state.status = "approved"
    elif (
        (action in ("answer", "skip") and state.status == "active" and state.topic)
        or (action == "revise" and state.can_revise)
    ):
        if action == "answer" and not command.answer:
            abort(400, description="Escreva uma resposta ou pule esta pergunta.")
        config = current_config()
        prompt = state.previous_progress if action == "revise" else state
        answer = command.answer if action != "skip" and command.answer else None
        use_ai = bool(
            answer and command.use_ai and prompt.topic in CAREER_QUESTIONS and not prompt.local_follow_up
        )
        if use_ai and not config.ai_consent.interview:
            abort(403, description="Autorize o uso de IA na entrevista em Configurações.")
        try:
            if action == "revise":
                state = revise_last_answer(state, config, answer, use_ai=use_ai)
            else:
                record_answer(state, config, answer, use_ai=use_ai)
                state.draft = ""
        except ValueError as error:
            abort(400, description=str(error))
        except RuntimeError as error:
            abort(422, description=str(error))
    else:
        abort(409, description="Essa ação não está disponível na etapa atual da entrevista.")

    state.revision += 1
    save_interview(data_dir, state)
    return state
