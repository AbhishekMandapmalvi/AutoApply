"""#168: watchlist -> poll saved feeds -> store -> score -> API, with the real wiring."""

# ruff: noqa: F401, F811  (imported fixtures are used as parameters)

from __future__ import annotations

import copy

from tests.integration_harness import no_network, world
from tests.real_fixtures import load_fixture

GH = "https://boards-api.greenhouse.io/v1/boards"
FIGMA_FEED = f"{GH}/figma/jobs?content=true"
ANTHROPIC_FEED = f"{GH}/anthropic/jobs?content=true"
ASHBY = "https://api.ashbyhq.com/posting-api/job-board/linear"
LEVER = "https://api.lever.co/v0/postings/palantir?mode=json"


def _serve_feeds(world):
    figma = load_fixture("greenhouse", "jobs_figma")
    anthropic = load_fixture("greenhouse", "jobs_anthropic")
    for board, feed in (("figma", figma), ("anthropic", anthropic)):
        world.web.serve(f"{GH}/{board}/jobs", feed)             # resolver
        world.web.serve(f"{GH}/{board}/jobs?content=true", feed)  # poller
    world.web.serve(ASHBY, load_fixture("ashby", "jobs_linear"))
    world.web.serve(LEVER, load_fixture("lever", "jobs_palantir"))
    for board, feed in (("figma", figma), ("anthropic", anthropic)):
        for job in [*feed["jobs"], {"id": 7000000001}]:
            _serve_questions(world, board, job["id"])
    return figma, anthropic


def _serve_questions(world, board: str, job_id: int) -> None:
    """Coverage reads the questions of every matching posting."""
    questions = load_fixture("greenhouse", "job_questions_figma")
    world.web.serve(f"{GH}/{board}/jobs/{job_id}?questions=true", {**questions, "id": job_id})


def _postings(world, company_id=None, **query) -> dict[str, dict]:
    if company_id:
        query["company_id"] = company_id
    text = "&".join(f"{k}={v}" for k, v in {"limit": 200, **query}.items())
    return {p["posting_id"]: p for p in world.get(f"/api/postings?{text}")["items"]}


def _last_poll(world, company_id) -> str | None:
    return world.company(company_id)["last_polled_at"]


def _next_round(world, ids: list[int]) -> None:
    """A day passes and the owner asks for a poll."""
    before = {i: _last_poll(world, i) for i in ids}
    world.clock.advance(86400)
    world.post("/api/monitor/run-now", status=202)
    world.until(lambda: all(_last_poll(world, i) != before[i] for i in ids), "the next poll")


def test_feed_to_dashboard_over_poll_cycles(world):
    figma, anthropic = _serve_feeds(world)
    world.configure(["Software Engineer"])
    world.start()

    ids = {
        "figma": world.add_company("Figma", "https://job-boards.greenhouse.io/figma"),
        "anthropic": world.add_company("Anthropic"),            # guessed from the name
        "linear": world.add_company("Linear", "https://jobs.ashbyhq.com/linear"),
        "palantir": world.add_company("Palantir", "https://jobs.lever.co/palantir"),
    }
    unsupported = world.add_company("Elsewhere", "https://careers.example.com/jobs")
    world.until(lambda: all(_last_poll(world, i) for i in ids.values()), "the first poll")

    for company_id in ids.values():
        company = world.company(company_id)
        assert (company["status"], company["last_poll_ok"]) == ("supported", True), company
    other = world.company(unsupported)
    assert other["status"] == "not_yet_supported" and other["reason"]

    # -- first cycle: everything is new and scored -----------------------------
    expected = {
        "figma": len(figma["jobs"]), "anthropic": len(anthropic["jobs"]),
        "linear": len(load_fixture("ashby", "jobs_linear")["jobs"]),
        "palantir": len(load_fixture("lever", "jobs_palantir")),
    }
    first = {name: _postings(world, cid) for name, cid in ids.items()}
    assert {name: len(found) for name, found in first.items()} == expected
    everything = [p for found in first.values() for p in found.values()]
    assert all(p["state"] == "new" for p in everything)
    matching = _postings(world, matching="true")
    assert matching and len(matching) < len(everything)
    assert all(p["score"] >= 50 for p in matching.values())
    assert world.get("/api/postings")["new_count"] == len(everything)

    world.post("/api/postings/seen", {"ids": [p["id"] for p in everything]})
    assert world.get("/api/postings")["new_count"] == 0

    # -- second cycle: changed, new, vanished, one feed fails -------------------
    changed = copy.deepcopy(figma)
    gone = str(changed["jobs"].pop(0)["id"])
    changed["jobs"][0]["title"] = "Staff Software Engineer"
    changed_id = str(changed["jobs"][0]["id"])
    added = copy.deepcopy(changed["jobs"][-1])
    added.update(id=7000000001, title="Software Engineer, New Team",
                 absolute_url="https://job-boards.greenhouse.io/figma/jobs/7000000001")
    changed["jobs"].append(added)
    world.web.serve(FIGMA_FEED, changed)
    world.web.serve(ANTHROPIC_FEED, {"error": "boom"}, status=500)
    world.received()
    world.events.clear()

    _next_round(world, list(ids.values()))

    figma_now = _postings(world, ids["figma"])
    assert figma_now["7000000001"]["state"] == "new"
    assert figma_now["7000000001"]["matches"] is True
    assert figma_now[changed_id]["title"] == "Staff Software Engineer"
    assert figma_now[changed_id]["state"] == "seen"
    assert figma_now[gone]["state"] == "seen"        # one miss is not yet closed

    failed = world.company(ids["anthropic"])
    assert failed["last_poll_ok"] is False and failed["last_error_code"] == "request_failed"
    assert {p["state"] for p in _postings(world, ids["anthropic"]).values()} == {"seen"}

    status = world.get("/api/monitor/status")
    assert status["running"] and not status["paused"]

    # -- third cycle: the vanished posting closes, the failed feed recovers ------
    world.web.serve(ANTHROPIC_FEED, anthropic)
    _next_round(world, list(ids.values()))
    closed = _postings(world, ids["figma"])[gone]
    assert closed["state"] == "closed" and closed["closed_at"]
    assert world.company(ids["anthropic"])["last_poll_ok"] is True
    assert gone not in _postings(world, matching="true", state="new")

    # -- the client heard about it ----------------------------------------------
    def figma_counts():
        return [data for name, data in world.received()
                if name == "postings_updated" and data["company_id"] == ids["figma"]]

    world.until(lambda: any(d["closed"] == 1 for d in figma_counts()), "the closed event")
    assert any(d["new"] == 1 and d["updated"] == 1 for d in figma_counts()), figma_counts()
    assert {"monitor_status", "coverage_updated"} <= {name for name, _ in world.events}

    # -- everything went through the guard, politely ----------------------------
    urls = world.web.urls()
    last: dict[str, float] = {}
    for url, at in world.web.requests:
        host = url.split("/")[2]
        if host not in last:
            assert url == f"https://{host}/robots.txt", f"{url} was fetched before the rules"
        else:
            assert at - last[host] >= 1.0, f"{host} was asked twice within a second"
        last[host] = at
    assert not any("careers.example.com" in url for url in urls)


def test_a_disallowed_feed_is_never_fetched(world):
    _serve_feeds(world)
    world.web.serve("https://boards-api.greenhouse.io/robots.txt",
                    "User-agent: *\nDisallow: /v1/boards/figma\n")
    world.configure(["Software Engineer"])
    world.start()
    company = world.add_company("Figma", "https://job-boards.greenhouse.io/figma")
    world.until(lambda: world.company(company)["status"] != "resolving", "resolving")

    found = world.company(company)
    assert found["status"] == "not_yet_supported"
    assert found["reason_code"] == "disallowed_by_rules" and found["reason"]
    assert FIGMA_FEED not in world.web.urls() and f"{GH}/figma/jobs" not in world.web.urls()
