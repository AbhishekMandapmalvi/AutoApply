"""Compare three real queries without sending the profile or printing API credentials."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from config.settings import AppConfig, load_config
from core.ai_engine import AIError, web_search_available
from core.sources import jsearch, serpapi
from core.sources.settings import get_key
from core.web_job_discovery import discover_web

DEFAULT_QUERIES = (
    ("Auxiliar de estoque", "Curitiba", "Paraná"),
    ("Assistente administrativo", "São Paulo", "São Paulo"),
    ("Enfermeiro", "Recife", "Pernambuco"),
)
PROVIDERS = {
    "jsearch": (jsearch.search, "OPENWEBNINJA_API_KEY", "JSearch"),
    "serpapi": (serpapi.search, "SERPAPI_API_KEY", "SerpApi"),
}


def _query(value):
    fields = [field.strip() for field in value.split("|")]
    if len(fields) != 3 or not all(fields) or any(len(field) > 120 for field in fields):
        raise argparse.ArgumentTypeError('Use "Cargo | Cidade | Estado", até 120 caracteres por campo.')
    return tuple(fields)


def _summary(title, city, region, provider, key):
    search, _, label = PROVIDERS[provider]
    started = time.monotonic()
    candidates, status = search(
        {"title": title, "city": city, "region": region, "country": "br", "page": 1, "limit": 10},
        credential=key,
    )
    hosts = Counter(urlsplit(job["url"]).hostname for job in candidates)
    return {
        "source": provider,
        "label": label,
        "query": [title, city, region],
        "state": status["state"],
        "message": status["message"],
        "received": status.get("received", len(candidates)),
        "jobs": len(candidates),
        "descriptions": sum(bool(job.get("description")) for job in candidates),
        "direct": sum(job.get("is_direct") is True for job in candidates),
        "origins": dict(sorted(hosts.items())),
        "quota_remaining": status["quota_remaining"],
        "elapsed_seconds": round(time.monotonic() - started, 2),
    }


def _show_report(report, baseline):
    reference = {tuple(row["query"]): row for row in baseline if row.get("state") == "ok"}
    for row in report:
        print(f"\n{row['label']} | {' / '.join(row['query'])}")
        if row["state"] != "ok":
            print(row["message"])
            continue
        print(
            f"{row['jobs']} vagas de {row['received']} registros, "
            f"{row['descriptions']} com descrição, {row['direct']} com link identificado como direto."
        )
        print("Publicadores por domínio:", ", ".join(f"{host} ({count})" for host, count in row["origins"].items()) or "nenhum")
        if (quota := row["quota_remaining"]) is not None:
            print(f"Cota restante estimada nesta sessão: {quota}")
        if old := reference.get(tuple(row["query"])):
            print(
                f"Diferença para a referência: {row['jobs'] - old['jobs']:+d} vagas, "
                f"{row['descriptions'] - old['descriptions']:+d} descrições."
            )


def _live_baseline(queries, parser):
    configured = load_config()
    if not configured or not configured.ai_consent.web_search or not web_search_available(configured.llm):
        parser.error("Conecte a IA e autorize a busca na web para medir o fluxo anterior.")
    baseline = []
    for role, city, region in queries:
        query = [role, city, region]
        cfg = AppConfig(
            profile=dict(first_name="", last_name="", email="", phone="", city="", state="", bio="", country="Brasil"),
            search_criteria=dict(job_titles=[role], locations=[f"{city}, {region}"], max_results=10),
            llm=configured.llm,
        )
        try:
            jobs, _ = discover_web(cfg)
        except (AIError, ValueError) as error:
            print(f"Referência anterior · {role} · {error}")
        else:
            with_description = sum(job.get("description_status") == "full" for job in jobs)
            print(f"Referência anterior · {role} · {len(jobs)} vagas, {with_description} descrições.")
            baseline.append({"query": query, "state": "ok", "jobs": len(jobs), "descriptions": with_description})
    return baseline


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--query", action="append", type=_query, metavar="CARGO|CIDADE|ESTADO")
    parser.add_argument("--source", choices=tuple(PROVIDERS), action="append")
    parser.add_argument("--prompt-keys", action="store_true", help="Pedir chaves em entrada oculta.")
    parser.add_argument("--output", type=Path, help="Salvar os contadores em JSON.")
    reference = parser.add_mutually_exclusive_group()
    reference.add_argument("--baseline", type=Path, help="JSON de referência com as mesmas três consultas.")
    reference.add_argument("--baseline-chatgpt", action="store_true", help="Fazer três buscas adicionais reais no fluxo anterior com a IA configurada.")
    args = parser.parse_args(argv)
    queries = args.query or DEFAULT_QUERIES
    if len(queries) != 3:
        parser.error("Use exatamente três consultas ou mantenha os exemplos.")
    baseline = []
    if args.baseline:
        try:
            baseline = json.loads(args.baseline.read_text(encoding="utf-8-sig"))["results"]
            for item in baseline:
                if (
                    not isinstance(item, dict) or not isinstance(item.get("query"), list)
                    or len(item["query"]) != 3 or not all(isinstance(v, str) for v in item["query"])
                    or type(item.get("jobs")) is not int or type(item.get("descriptions")) is not int
                ):
                    raise ValueError
        except (KeyError, TypeError, ValueError, OSError):
            parser.error("Arquivo de referência inválido.")
    report = []
    for source in dict.fromkeys(args.source or PROVIDERS):
        _, env_name, label = PROVIDERS[source]
        key = os.environ.get(env_name, "").strip() or get_key(source)
        if not key and args.prompt_keys:
            key = getpass.getpass(f"Chave {label} (Enter para pular): ").strip()
        report.extend(_summary(*query, source, key) for query in queries)
    if args.baseline_chatgpt and any(row["state"] == "ok" for row in report):
        baseline = _live_baseline(queries, parser)
    _show_report(report, baseline)
    if args.output:
        args.output.write_text(json.dumps({"results": report, "baseline": baseline}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if any(row["state"] == "ok" for row in report) else 1


if __name__ == "__main__":
    raise SystemExit(main())
