"""Run vacancy sources independently, retaining usable results on partial failure."""

import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor, wait

from core.ai_engine import AIError, web_search_available
from core.job_discovery import fetch_board
from core.sources.candidates import identity_keys, merge_candidates, normalize_candidate
from core.sources.query import relocation_queries, search_query
from core.sources.settings import KEYED, LABELS, get_key, load_sources
from core.sources.title_matching import title_compatibility

_MAX_CALLS = 16
_DISCOVERY_TIMEOUT = 123
_MAX_ENRICH = 12
_SOURCE_ORDER = {"jsearch": 0, "serpapi": 0, "web": 2}


def _status(label, state, message="", **details):
    return {"label": label, "state": state, "message": message, **details}


def _broadening(query):
    for key, empty, label in (
        ("radius_km", None, "raio"), ("city", "", "cidade"),
        ("levels", [], "senioridade"), ("contracts", [], "tipo de contrato"),
    ):
        if query[key]:
            return {**query, key: empty}, f"Segunda rodada ampliou o filtro de {label}."
    return None, ""


def _aggregated(module, query, titles, credential, *, destinations=()):
    markets = (query, *destinations)
    pending = deque((index, title, 1, None) for title in titles for index in range(len(markets)))
    deadline = time.monotonic() + 96
    results, rejected, seen, visited = [], [], set(), set()
    received, calls = 0, 0
    last = {}
    messages = []
    broad, explanation = _broadening(query)
    while calls < _MAX_CALLS and time.monotonic() < deadline:
        if len(seen) >= query["limit"] and len(visited) == len(markets):
            break
        if not pending:
            if not broad or len(seen) >= min(5, query["limit"]):
                break
            markets, broad = (broad,), None
            visited.clear()
            pending.extend((0, title, 1, None) for title in titles)
            messages.append(explanation)
        index, title, page, cursor = pending.popleft()
        visited.add(index)
        attempt = {**markets[index], "title": title, "page": page, "cursor": cursor}
        rows, last = module.search(attempt, credential=credential)
        calls += 1
        results.extend(rows)
        seen.update(row.get("url") for row in rows if row.get("url"))
        received += last.get("received", len(rows))
        rejected.extend(last.get("discarded") or [])
        if last.get("message") and last["message"] not in messages:
            messages.append(last["message"])
        if last["state"] == "error" or last.get("quota_remaining") == 0:
            break
        if last.get("has_more"):
            pending.append((index, title, page + 1, last.get("next_cursor")))
    if pending and len(seen) < query["limit"] and (calls >= _MAX_CALLS or time.monotonic() >= deadline):
        messages.append("A consulta atingiu o orçamento local de paginação.")
    return results, {
        **last, "state": "partial" if results and last.get("state") == "error" else last.get("state", "ok"),
        "received": received, "discarded": rejected, "message": " ".join(messages),
        "rounds": [explanation] if explanation in messages else [],
    }


def _standard_boards(source, boards):
    with ThreadPoolExecutor(max_workers=min(4, len(boards))) as executor:
        pending = {executor.submit(fetch_board, source, board): board for board in boards}
        rows, errors = [], []
        for task, board in pending.items():
            try:
                rows.extend(task.result())
            except Exception as error:
                errors.append(f"{board}: falha ao consultar ({type(error).__name__}).")
    return rows, {"state": "partial" if errors and rows else "error" if errors else "ok",
                  "message": " ".join(errors)}


def _paged_boards(source, boards, query, titles):
    from core.sources import ats

    markets = [query]
    if source == "smartrecruiters":
        markets.extend(relocation_queries(query, require_country_code=True))
    pending = deque((index, title, 1) for title in (titles or [""]) for index in range(len(markets)))
    seen, visited, rows, errors = set(), set(), [], []
    deadline = time.monotonic() + 70
    for _ in range(_MAX_CALLS):
        if not pending or time.monotonic() >= deadline:
            break
        if len(seen) >= query["limit"] and len(visited) == len(markets):
            break
        index, title, page = pending.popleft()
        visited.add(index)
        batch, status = ats.search({**markets[index], "title": title, "page": page}, provider=source, boards=boards)
        rows.extend(batch)
        seen.update(row["url"] for row in batch)
        errors.extend(status.get("errors") or [])
        if status.get("state") == "error":
            break
        if status.get("has_more"):
            pending.append((index, title, page + 1))
    return rows, {"state": "partial" if errors and rows else "error" if errors else "ok",
                  "message": " ".join(dict.fromkeys(errors))}


def _fetch(source, query, titles, boards, config):
    if source in KEYED:
        from core.sources import jsearch, serpapi

        credential = get_key(source)
        if not credential:
            return [], {"state": "skipped", "message": "Configure uma chave no cofre."}
        if not titles:
            return [], {"state": "skipped", "message": "Informe cargos ou competências para pesquisar."}
        module = jsearch if source == "jsearch" else serpapi
        destinations = relocation_queries(query, require_country_code=source == "jsearch")
        return _aggregated(module, query, titles, credential, destinations=destinations)
    if source == "web":
        from core.sources import web

        if not config.ai_consent.web_search or not web_search_available(config.llm):
            return [], {"state": "skipped", "message": "Conecte a IA e autorize a busca na web em Configurações."}
        if not titles:
            return [], {"state": "skipped", "message": "Informe cargos ou competências para pesquisar."}
        return web.search(query, llm=config.llm, titles=titles)
    if not boards:
        return [], {"state": "skipped", "message": "Cadastre empresas para esta fonte."}
    if source in ("greenhouse", "lever"):
        return _standard_boards(source, boards[:12])
    return _paged_boards(source, boards, query, titles)


def _ordered_results(jobs, titles):
    return sorted(
        jobs,
        key=lambda job: (
            title_compatibility(job["title"], titles) or 0,
            job["link_confirmed"], job["description_status"] == "full",
            -_SOURCE_ORDER.get(job["source"], 1),
        ),
        reverse=True,
    )


def _deduplicate(candidates, discarded):
    jobs, by_key, owned_keys = {}, {}, {}
    for index, job in enumerate(candidates):
        keys = identity_keys(job)
        duplicates = {by_key[key] for key in keys if key in by_key}
        if duplicates:
            owner = min(duplicates)
            discarded.append({
                "source": job["source"], "title": job["title"],
                "reason": "Duplicata. O link foi reunido com o anúncio correspondente.",
            })
            for prior in sorted(duplicates):
                keys.update(owned_keys.pop(prior))
                job = merge_candidates(jobs.pop(prior), job)
        else:
            owner = index
        jobs[owner] = job
        owned_keys[owner] = keys
        for key in keys:
            by_key[key] = owner
    return list(jobs.values())


def _enrich(jobs):
    from core.sources.public_page import fetch_job

    possible = [job for job in jobs if job["description_status"] != "full" and job["link_confirmed"]][:_MAX_ENRICH]
    if not possible:
        return
    pool = ThreadPoolExecutor(max_workers=4)
    tasks = {pool.submit(fetch_job, job["original_url"]): job for job in possible}
    done, _ = wait(tasks, timeout=19)
    pool.shutdown(wait=False, cancel_futures=True)
    for task in done:
        job = tasks[task]
        try:
            fields = task.result()
            if fields:
                merged = normalize_candidate({**job, **{name: value for name, value in fields.items() if value}},
                                             job["source"])
                for name in ("location", "work_mode", "description", "description_status", "required", "preferred", "published_at"):
                    job[name] = merged[name]
        except (ValueError, OSError, TypeError):
            continue


def discover_all(config):
    query, titles, discarded = search_query(config)
    options = load_sources()
    boards = {**options["boards"], "greenhouse": config.search_criteria.greenhouse_boards,
              "lever": config.search_criteria.lever_boards}
    pool = ThreadPoolExecutor(max_workers=len(LABELS))
    tasks = {
        source: pool.submit(_fetch, source, query, titles, boards.get(source), config)
        for source in LABELS if options["enabled"][source]
    }
    done, _ = wait(tasks.values(), timeout=_DISCOVERY_TIMEOUT)
    pool.shutdown(wait=False, cancel_futures=True)
    candidates, statuses, rounds, errors = [], [], [], []
    for source, label in LABELS.items():
        task = tasks.get(source)
        rows = []
        if task is None:
            details = _status(label, "skipped", "Fonte desativada.")
        elif task not in done:
            details = _status(label, "error", "A fonte excedeu o tempo de resposta.")
        else:
            try:
                rows, details = task.result()
            except (AIError, ValueError) as error:
                details = _status(label, "error", str(error))
            except Exception as error:
                details = _status(label, "error", f"Falha ao consultar a fonte ({type(error).__name__}).")
        received = details.get("received", len(rows))
        status = {
            "id": source, "label": label, "state": details["state"], "received": received,
            "accepted": 0, "quota_remaining": details.get("quota_remaining"),
            "message": details.get("message", ""),
        }
        if details["state"] in ("partial", "error"):
            errors.append(f"{label} · {status['message']}")
        statuses.append(status)
        rounds.extend(details.get("rounds") or [])
        discarded.extend({**item, "source": source} for item in details.get("discarded") or [])
        for row in rows:
            try:
                candidates.append(normalize_candidate(row, source))
            except ValueError as error:
                discarded.append({"source": source, "title": str(row.get("title", ""))[:160], "reason": str(error)})
    unique = _ordered_results(_deduplicate(candidates, discarded), titles)
    _enrich(unique[:query["limit"]])
    return unique, {"sources": statuses, "discarded": discarded, "rounds": list(dict.fromkeys(rounds))}, errors
