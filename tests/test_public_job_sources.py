import json
import socket
import time
from email.message import EmailMessage
from unittest.mock import Mock

import pytest

from core.sources import alerts, ats, links, public_page


@pytest.mark.parametrize(("first", "second", "identity"), [
    ("https://boards.greenhouse.io/acme/jobs/123?gh_src=ref",
     "https://job-boards.greenhouse.io/embed/job_app?for=ACME&token=123", "greenhouse:acme:123"),
    ("https://jobs.lever.co/acme/uuid/apply?source=x",
     "https://jobs.lever.co/acme/uuid", "lever:acme:uuid"),
    ("https://apply.workable.com/acme/j/D7EC807206/apply/",
     "https://apply.workable.com/j/D7EC807206", "workable:d7ec807206"),
    ("https://jobs.ashbyhq.com/acme/aabb7788-5eaf-4de0-bb4b-2b26020cc110?jobBoardSource=x",
     "https://jobs.ashbyhq.com/acme/aabb7788-5eaf-4de0-bb4b-2b26020cc110/application", "ashby:acme:aabb7788-5eaf-4de0-bb4b-2b26020cc110"),
    ("https://jobs.smartrecruiters.com/Acme/12345-assistente-de-estoque?oga=true",
     "https://jobs.smartrecruiters.com/acme/12345-assistente-de-estoque/apply", "smartrecruiters:acme:12345"),
    ("https://www.linkedin.com/jobs/view/estoquista-at-acme-43210/?trackingId=x",
     "https://br.linkedin.com/jobs/view/43210", "linkedin:43210"),
    ("https://br.indeed.com/viewjob?jk=abcdef00&from=jobalert",
     "https://br.indeed.com/rc/clk?jk=abcdef00", "indeed:abcdef00"),
    ("https://www.glassdoor.com.br/job-listing/job.htm?jl=22",
     "https://www.glassdoor.com/job-listing/other.htm?jl=22", "glassdoor:22"),
    ("https://acme.gupy.io/jobs/4321?jobBoardSource=gupy",
     "https://acme.gupy.io/jobs/4321", "gupy:acme.gupy.io:4321"),
    ("https://www.infojobs.com.br/vaga-de-assistente__12345.aspx?utm_medium=alert",
     "https://infojobs.com.br/vaga-de-assistente__12345.aspx", "infojobs:12345"),
    ("https://acme.pandape.infojobs.com.br/Detail/1234",
     "https://acme.pandape.infojobs.com.br/detail/1234?source=list", "pandape:acme.pandape.infojobs.com.br:1234"),
    ("https://www.vagas.com.br/vagas/v123/assistente-de-estoque",
     "https://vagas.com.br/vagas/v123", "vagas.com.br:123"),
])
def test_link_variants_keep_job_identity(first, second, identity):
    assert links.is_posting_link(first)
    assert links.reference(first) == links.reference(second) == identity


def test_normalization_rejects_non_web_or_nonpublic_urls_and_keeps_posting_ids():
    assert links.normalize_link("https://careers.acme.com/jobs?posting_id=103&utm_medium=alert#apply") == (
        "https://careers.acme.com/jobs?posting_id=103"
    )
    assert not links.is_posting_link("https://www.linkedin.com/jobs/search")
    for url in (
        "javascript:0", "http://acme.com/jobs/1", "https://acme.com:8000/jobs/1",
        "https://localhost/jobs/1", "https://127.0.0.1/jobs/1", "https://user@acme.com/jobs/1",
    ):
        assert not links.normalize_link(url)


def test_alert_import_reads_mime_html_without_private_queries_or_generic_navigation():
    email = EmailMessage()
    email["From"] = "alerts@example.com"
    email["To"] = "candidate@example.com"
    email.set_content("Veja as vagas na versão HTML.")
    email.add_alternative(
        '<a href="https://www.linkedin.com/jobs/view/43210/?trackingId=secret">Estoquista</a>'
        '<a href="https://www.linkedin.com/jobs/view/acme-43210/">Ver vaga</a>'
        '<a href="https://www.linkedin.com/jobs/search">Pesquisar</a>'
        '<a href="https://example.com/job/assistente?token=private">Assistente de estoque</a>',
        subtype="html",
    )
    results = alerts.extract_alert(email.as_bytes(), eml=True)
    assert [(job["title"], job["url"]) for job in results] == [
        ("Estoquista", "https://www.linkedin.com/jobs/view/43210"),
        ("Assistente de estoque", "https://example.com/job/assistente"),
    ]
    assert all(not job["description"] for job in results)
    pasted = "[Assistente de estoque](https://jobs.acme.com/jobs/123)\n"
    assert alerts.extract_alert(pasted)[0]["title"] == "Assistente de estoque"


def test_direct_fetch_is_disabled_for_protected_sources(monkeypatch):
    fail = Mock(side_effect=AssertionError("Protected source must not be fetched"))
    monkeypatch.setattr(public_page, "_get", fail)
    for url in (
        "https://linkedin.com/jobs/view/123",
        "https://br.indeed.com/viewjob?jk=abcdef",
        "https://www.glassdoor.com.au/job-listing/direct.htm?jl=123",
        "https://acme.gupy.io/jobs/42",
    ):
        assert public_page.fetch_job(url) == {}
    fail.assert_not_called()


def test_public_dns_rejects_private_and_mixed_addresses(monkeypatch):
    def resolver(host, port, **kwargs):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", (address, port))
            for address in ("8.8.8.8", "10.0.2.5")
        ]

    monkeypatch.setattr(socket, "getaddrinfo", resolver)
    with pytest.raises(ValueError, match="público"):
        public_page._resolve("example.com", time.monotonic() + 1)


def test_pin_uses_resolved_ip_and_keeps_tls_hostname(monkeypatch):
    raw = Mock()
    encrypted = Mock()
    connect = Mock(return_value=raw)
    wrap_socket = Mock(return_value=encrypted)
    monkeypatch.setattr(socket, "create_connection", connect)
    monkeypatch.setattr(public_page, "_SSL", Mock(wrap_socket=wrap_socket))
    conn = public_page._PinnedHTTPS("example.com", "8.8.8.8", time.monotonic() + 1)
    conn.connect()
    assert connect.call_args.args[0] == ("8.8.8.8", 443)
    wrap_socket.assert_called_once_with(raw, server_hostname="example.com")
    assert conn.sock is encrypted
    conn.close()


def test_redirect_starts_a_new_resolution_and_does_not_request_private_destination(monkeypatch):
    class TestResolver:
        def __init__(self):
            self.seen = []

        def __call__(self, host, port, **kwargs):
            self.seen.append(host)
            address = "8.8.8.8" if host == "jobs.example.com" else "192.168.1.10"
            return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", (address, port))]

    resolver = TestResolver()
    monkeypatch.setattr(socket, "getaddrinfo", resolver)
    response = Mock(status=302)
    response.getheader.return_value = "https://next.example.com/jobs/123"
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    pinned = Mock()
    pinned.return_value.getresponse.return_value = response
    monkeypatch.setattr(public_page, "_PinnedHTTPS", pinned)
    with pytest.raises(ValueError, match="público"):
        public_page.fetch_job("https://jobs.example.com/jobs/123")
    assert resolver.seen == ["jobs.example.com", "next.example.com"]
    assert pinned.call_count == 1


def test_jsonld_selects_specific_posting_and_preserves_published_fields(monkeypatch):
    url = "https://carreiras.acme.com/jobs/estoquista"
    job = {
        "@type": "JobPosting", "title": "Estoquista", "url": url,
        "hiringOrganization": {"name": "Acme"}, "description": "<p>Organização do estoque.</p>",
        "jobLocation": {"address": {"addressLocality": "Recife", "addressRegion": "PE"}},
        "datePosted": "2026-12-13", "identifier": {"value": "ref1"}, "jobLocationType": "TELECOMMUTE",
    }
    schema = {"@graph": [{"@type": "WebPage"}, {"@type": "JobPosting", "title": "Outra vaga"}, job]}
    page = f'<script type="application/ld+json">{json.dumps(schema)}</script>'.encode()
    monkeypatch.setattr(public_page, "_get", Mock(return_value=(200, "", "text/html", page)))
    candidate = public_page.fetch_job(url)
    assert candidate["title"] == "Estoquista"
    assert candidate["description"] == "Organização do estoque."
    assert candidate["location"] == "Recife, PE"
    assert candidate["published_at"] == "2026-12-13"
    assert candidate["work_mode"] == "remote"
    assert public_page.parse_job_page(page, "https://carreiras.acme.com/jobs/other") == {}


def test_page_falls_back_to_its_published_summary_without_promoting_it_to_full():
    url = "https://carreiras.acme.com/jobs/estoquista"
    page = (f'<meta property="og:url" content="{url}">'
            '<meta property="og:title" content="Estoquista">'
            '<meta property="og:description" content="Abertura para organização de estoque.">').encode()
    parsed = public_page.parse_job_page(page, url)
    assert parsed["title"] == "Estoquista"
    assert parsed["description_status"] == "snippet"
    assert public_page.parse_job_page(page, "https://carreiras.acme.com/jobs/outro") == {}


@pytest.fixture(autouse=True)
def clear_board_cache():
    ats._public_board.cache_clear()
    yield
    ats._public_board.cache_clear()


def test_ashby_public_board_reuses_page_data_and_reports_partial_failure(monkeypatch):
    def board_get(url, params=None):
        if url.endswith("/absent"):
            raise ValueError
        return {"jobs": [
            {"id": "1", "title": "Estoquista", "jobUrl": "https://jobs.ashbyhq.com/acme/role1",
             "descriptionPlain": "Separar e conferir materiais do estoque.", "publishedAt": "2026-12-08",
             "location": "Recife, PE", "workplaceType": "OnSite"},
            {"id": "2", "title": "Assistente de estoque", "jobUrl": "https://jobs.ashbyhq.com/acme/role2",
             "descriptionHtml": "<p>Organizar o estoque.</p>", "isListed": True},
            {"id": "3", "title": "Auxiliar de estoque", "jobUrl": "https://jobs.ashbyhq.com/acme/role3",
             "isListed": False},
        ]}

    get = Mock(side_effect=board_get)
    monkeypatch.setattr(ats, "_json", get)
    query = {"title": "estoque", "limit": 1}
    first, status = ats.search(query, provider="ashby", boards=["acme", "absent"])
    second, done = ats.search({**query, "page": 2}, provider="ashby", boards=["acme"])
    assert first[0]["title"] == "Assistente de estoque"
    assert first[0]["description_status"] == "full"
    assert second[0]["work_mode"] == "on-site"
    assert status["state"] == "ok" and status["has_more"] and status["errors"]
    assert not done["has_more"]
    assert get.call_count == 2


def test_workable_uses_public_widget_and_preferred_published_date(monkeypatch):
    get = Mock(return_value={
        "name": "Acme Operações",
        "jobs": [{
            "shortcode": "F3A2099B3F", "title": "Auxiliar de estoque",
            "url": "https://apply.workable.com/j/F3A2099B3F", "published_on": "2026-12-10",
            "created_at": "2026-11-30", "description": "<p>Receber materiais.</p>",
            "city": "Curitiba", "state": "PR", "country": "Brasil", "telecommuting": False,
        }],
    })
    monkeypatch.setattr(ats, "_json", get)
    result, status = ats.search({}, provider="workable", boards=["acme"])
    get.assert_called_once_with("https://apply.workable.com/api/v1/widget/accounts/acme", {"details": "true"})
    assert status["state"] == "ok"
    assert result[0]["company"] == "Acme Operações"
    assert result[0]["location"] == "Curitiba, PR, Brasil"
    assert result[0]["published_at"] == "2026-12-10"
    assert result[0]["work_mode"] == ""


def test_smartrecruiters_uses_public_detail_and_ignores_payload_ref(monkeypatch):
    results = [
        {"content": [{"id": "123", "ref": "https://untrusted.example.com/foreign"}], "totalFound": 20},
        {
            "id": "123", "name": "Assistente de estoque", "active": True,
            "postingUrl": "https://jobs.smartrecruiters.com/Acme/123-assistente",
            "company": {"name": "Acme"}, "location": {"city": "Recife", "country": "br", "hybrid": True},
            "releasedDate": "2026-12-10", "jobAd": {"sections": {
                "jobDescription": {"title": "Atividades", "text": "<p>Conferir materiais.</p>"},
                "qualifications": {"title": "Requisitos", "text": "Experiência com estoque."},
            }},
        },
    ]
    get = Mock(side_effect=results)
    monkeypatch.setattr(ats, "_json", get)
    jobs, status = ats.search({"title": "estoque", "country": "br", "page": 2, "limit": 5},
                              provider="smartrecruiters", boards=["Acme"])
    assert get.call_args_list[0].args == (
        "https://api.smartrecruiters.com/v1/companies/Acme/postings",
        {"limit": 5, "offset": 5, "q": "estoque", "country": "br"},
    )
    assert get.call_args_list[1].args == ("https://api.smartrecruiters.com/v1/companies/Acme/postings/123",)
    assert status["has_more"]
    assert jobs[0]["work_mode"] == "hybrid"
    assert "Experiência com estoque." in jobs[0]["description"]
