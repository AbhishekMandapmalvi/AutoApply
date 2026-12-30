"""#171: saved question lists -> coverage -> needs-answer -> legal approvals, real parts."""

# ruff: noqa: F401, F811  (imported fixtures are used as parameters)

from __future__ import annotations

import copy
import threading

from tests.integration_harness import no_network, world
from tests.real_fixtures import load_fixture

GH = "https://boards-api.greenhouse.io/v1/boards"
DUBLIN, LONDON = "Dublin", "London"
SF, PARIS = "San Francisco, CA", "Paris, France"


def _renumbered(questions: dict, offset: int) -> dict:
    """The same labels with other option values, as another posting would send them."""
    changed = copy.deepcopy(questions)
    for entry in changed["questions"]:
        for field in entry["fields"]:
            for value in field.get("values") or []:
                value["value"] = value["value"] + offset
    return changed


# posting key -> (board, company, job id, location, question list)
def _postings() -> dict[str, tuple[str, str, int, str, dict]]:
    lists = {name: load_fixture("greenhouse", f"job_questions_{name}")
             for name in ("figma", "anthropic", "databricks", "stripe")}
    stripe = lists["stripe"]
    return {
        "figma_sf": ("figma", "Figma", lists["figma"]["id"], SF, lists["figma"]),
        "figma_paris": ("figma", "Figma", 7000000002, PARIS, lists["figma"]),
        "anthropic": ("anthropic", "Anthropic", lists["anthropic"]["id"], SF,
                      lists["anthropic"]),
        "databricks": ("databricks", "Databricks", lists["databricks"]["id"],
                       "Mountain View, California", lists["databricks"]),
        "stripe": ("stripe", "Stripe", stripe["id"], DUBLIN, stripe),
        "stripe_london": ("stripe", "Stripe", 7000000003, LONDON, _renumbered(stripe, 1000)),
        "acme": ("acme", "Acme", 7000000004, DUBLIN, _renumbered(stripe, 2000)),
    }


def _serve(world, postings) -> None:
    boards: dict[str, list[dict]] = {}
    for board, _company, job_id, location, questions in postings.values():
        boards.setdefault(board, []).append({
            "id": job_id, "title": "Software Engineer", "location": {"name": location},
            "updated_at": questions["updated_at"],
            "absolute_url": f"https://job-boards.greenhouse.io/{board}/jobs/{job_id}",
        })
        world.web.serve(f"{GH}/{board}/jobs/{job_id}?questions=true",
                        {**questions, "id": job_id})
    for board, jobs in boards.items():
        world.web.serve(f"{GH}/{board}/jobs", {"jobs": jobs})
        world.web.serve(f"{GH}/{board}/jobs?content=true", {"jobs": jobs})


def _required(questions: dict) -> int:
    """Required questions of a saved list, counted from the file itself."""
    entries = questions["questions"] + (questions.get("location_questions") or [])
    entries += [q for block in questions.get("compliance") or [] for q in block["questions"]]
    count = sum(1 for e in entries
                if e["required"] and any(f["type"] != "input_hidden" for f in e["fields"]))
    return count + (questions.get("education") == "education_required")


def _start(world) -> dict[str, int]:
    """Add the companies and wait for coverage. Returns posting key -> row id."""
    postings = _postings()
    _serve(world, postings)
    world.configure(["Software Engineer"])
    world.start()
    for board, company in dict((p[0], p[1]) for p in postings.values()).items():
        world.add_company(company, f"https://job-boards.greenhouse.io/{board}")

    def covered():
        found = world.coverage()
        return (len(found) == len(postings)
                and all(c is not None and c.status != "error" for c in found.values()))

    world.until(covered, "coverage of every posting")
    by_job = {p.record.posting_id: p.id for p in world.services.postings.list_actionable()}
    return {key: by_job[str(value[2])] for key, value in postings.items()}


def _items(world) -> list[dict]:
    return world.get("/api/needs-answer?limit=200")["items"]


def _value(item: dict):
    """What the owner types or picks for one listed question."""
    options = [o["value"] for o in item["options"]]
    if item["question"].startswith("Have you ever worked for any company"):
        return "No"             # a "Yes" is asked again for each company
    if item["field_type"] == "number":
        return 6
    if item["field_type"] == "single_select":
        return options[0]
    if item["field_type"] == "multi_select":
        return options[:1]
    if item["field_type"] == "boolean":
        return True
    known = {"First Name": "Jane", "Last Name": "Doe", "Email": "jane@example.com",
             "Phone": "555-0100"}
    return known.get(item["question"], "A written answer")


def _answerable(item: dict) -> bool:
    return item["field_type"] not in ("file", "unsupported")


def _filled(world) -> dict[int, int]:
    return {i: c.required_filled for i, c in world.coverage().items()}


def _answer_all(world) -> None:
    """Answer every listed question as the screen would, checking what each one changes."""
    for _ in range(100):
        item = next((i for i in _items(world) if _answerable(i)), None)
        if item is None:
            return
        affected = {p["id"]: p["company_name"] for p in item["postings"]}
        body = {"question_key": item["question_key"], "value": _value(item)}
        if item["category"] == "legal":
            # A legal choice is stored for one employer at a time.
            company = sorted(set(affected.values()))[0]
            body["company"] = company
            affected = {i: name for i, name in affected.items() if name == company}
        before = _filled(world)
        result = world.post("/api/needs-answer/answer", body)
        after = _filled(world)
        for posting_id in affected:
            assert after[posting_id] > before[posting_id], (item["question"], posting_id)
        assert result["cleared_postings"] == len(affected), item["question"]
        left = [p["id"] for i in _items(world) if i["question_key"] == item["question_key"]
                for p in i["postings"]]
        assert not set(left) & set(affected), item["question"]
    raise AssertionError("questions keep coming back")


def test_every_required_question_is_answered_or_listed(world):
    ids = _start(world)
    listed = {(p["id"], i["question_key"]) for i in _items(world) for p in i["postings"]}

    for key, (_board, _company, _job, _location, questions) in _postings().items():
        coverage = world.coverage()[ids[key]]
        assert coverage.required_total == _required(questions), key
        # Less than all where one entry stands for two fields or a follow-up waits (#220).
        assert coverage.required_total >= (
            coverage.required_filled + len(coverage.gaps) + len(coverage.legal_pending)), key
        assert coverage.gaps or coverage.required_filled == coverage.required_total, key
        assert {(coverage.posting_id, g.question_key) for g in coverage.gaps} <= listed, key
    assert world.coverage()[ids["anthropic"]].legal_pending


def test_answers_and_approvals_complete_the_postings(world):
    ids = _start(world)
    # A stored answer worded a little differently: offered once, never filled by itself.
    world.post("/api/answers", {
        "kind": "standing", "question": "How did you hear about this role?",
        "value": "A friend", "value_type": "text", "category": "general"}, 201)

    def near():
        return next((i for i in _items(world)
                     if i["question"] == "How did you hear about this job?"
                     and i["suggestion"]), None)

    offered = world.until(near, "the near match")
    before = _filled(world)[ids["databricks"]]
    result = world.post("/api/needs-answer/confirm", {
        "question_key": offered["question_key"], "accept": True,
        "answer_id": offered["suggestion"]["answer_id"]})
    assert result["cleared_postings"] == 1
    assert _filled(world)[ids["databricks"]] > before

    authorized = {i["question"]: i for i in _items(world)
                  if i["question"].startswith("Are you legally authorized to work in")}
    # One entry per country, whatever the number of cities, companies and wordings.
    assert {"Are you legally authorized to work in France?",
            "Are you legally authorized to work in the United States?"} <= set(authorized)

    opt_in = [i for i in _items(world) if "WhatsApp" in i["question"]]
    assert len(opt_in) == 1 and opt_in[0]["category"] == "legal"
    assert {p["company_name"] for p in opt_in[0]["postings"]} == {"Stripe", "Acme"}

    _answer_all(world)

    # What is left cannot be stored: it stays listed, not dropped.
    assert {i["field_type"] for i in _items(world)} == {"unsupported"}

    pending = world.get("/api/legal?status=pending")
    assert pending and {a["employer"] for a in pending} == {"Anthropic"}
    assert world.coverage()[ids["anthropic"]].status == "gaps"
    for approval in pending:
        world.post(f"/api/legal/{approval['id']}/approve", {"text_hash": approval["text_hash"]})

    complete = ["figma_sf", "figma_paris", "anthropic", "databricks"]
    world.until(lambda: all(world.coverage()[ids[k]].status == "complete" for k in complete),
                "coverage after the approvals")

    # A full recheck from the saved question lists agrees with the incremental one.
    world.services.coverage.refresh_all()
    final = world.coverage()
    for key, posting_id in ids.items():
        coverage = final[posting_id]
        if key in complete:
            assert coverage.status == "complete", (key, coverage.gaps, coverage.legal_pending)
        else:   # these forms also ask for education, which no stored answer can fill
            assert [g.field_name for g in coverage.gaps] == ["education"], (key, coverage.gaps)


def test_a_check_running_while_the_owner_answers_does_not_undo_the_answer(world):
    ids = _start(world)
    world.services.coverage_worker.stop()      # no later run may repair the result
    matcher = world.services.coverage.matcher
    match = matcher.match
    reading, answered = threading.Event(), threading.Event()

    def slow_match(question, *args, **kwargs):
        result = match(question, *args, **kwargs)
        # Held after this question was judged unanswered, before the result is saved.
        if (threading.current_thread().name == "slow-check"
                and question.label == "How did you hear about this job?"):
            reading.set()
            answered.wait(5)
        return result

    world.monkeypatch.setattr(matcher, "match", slow_match)
    check = threading.Thread(
        name="slow-check",
        target=world.services.coverage.refresh_posting, args=(ids["databricks"],))
    check.start()
    assert reading.wait(30)
    item = next(i for i in _items(world) if i["question"].startswith("How did you hear about"))
    threading.Timer(0.5, answered.set).start()
    world.post("/api/needs-answer/answer",
               {"question_key": item["question_key"], "value": "Someone I know"})
    answered.set()
    check.join(30)

    gaps = world.coverage()[ids["databricks"]].gaps
    assert item["question_key"] not in {g.question_key for g in gaps}


def test_the_owner_s_filter_decides_questions_and_queue(world):
    """#212: with the real stores, workers and queue."""
    ids = _start(world)
    kept = {ids[key] for key in ("figma_sf", "anthropic", "databricks")}    # the others: Europe

    def asked_for():
        return {p["id"] for item in _items(world) for p in item["postings"]}

    everything = asked_for()
    assert everything - kept
    world.put("/api/postings/saved-filter", {"country": ["US"]})
    assert asked_for() == everything & kept
    assert world.get("/api/dashboard")["questions"] == len(_items(world))

    def queued():
        return {i["posting_id"] for i in world.get("/api/queue")["items"]
                if i["state"] == "prepared"}

    world.until(lambda: queued() <= kept, "the queue to follow the filter")
    world.put("/api/postings/saved-filter", {})
    assert asked_for() == everything
