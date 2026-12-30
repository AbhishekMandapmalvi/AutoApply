"""How well a posting fits the owner's resume (#256).

Compares what a posting asks for with the text of the resume and a few stored facts. Pure:
no I/O, no model. What a posting does not say is unknown and is never held against it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import lru_cache

from core.job_facets import _heading, read_sponsorship

# name: other ways to write it. Compared by whole words, whatever the case.
_SKILLS = """
Python; Java; JavaScript: js|ecmascript; TypeScript; C++: cpp|c plus plus; C#: c sharp|csharp; Go: golang; Rust;
Kotlin; Scala; Ruby; Ruby on Rails: rails; PHP; Perl; MATLAB; Objective-C; Haskell; Elixir; Erlang; Clojure;
Groovy; Bash: shell scripting|shell scripts; PowerShell; SQL; HTML: html5; CSS: css3|scss|sass; WebAssembly: wasm;
React: react.js|reactjs; React Native; Angular: angularjs; Vue: vue.js|vuejs; Svelte; Next.js: nextjs; Redux;
Node.js: nodejs|node js; Express.js: expressjs; Django; Flask; FastAPI; Spring Boot; Spring Framework; .NET: dotnet|asp.net;
GraphQL; gRPC; REST APIs: rest api|restful|restful apis; Protobuf: protocol buffers; WebSockets: websocket;
Microservices: microservice|micro-services; Distributed systems: distributed system; Event-driven architecture: event driven|event-driven;
System design; API design; Object-oriented design: object oriented|object-oriented|oop; Data structures; Algorithms;
AWS: amazon web services|ec2|aws lambda; Azure: microsoft azure; GCP: google cloud|google cloud platform; Kubernetes: k8s|eks|gke;
Docker: containers|containerization; Terraform; Ansible; Helm; CloudFormation; Pulumi; Serverless; Linux: unix; Networking: tcp/ip;
CI/CD: continuous integration|continuous delivery|continuous deployment|ci cd; Jenkins; GitHub Actions; GitLab; Argo CD: argocd;
Git; Infrastructure as code: iac; Site reliability: sre|site reliability engineering; Observability; Prometheus; Grafana;
Datadog; Splunk; OpenTelemetry; Incident response: on-call|on call; PostgreSQL: postgres; MySQL; SQL Server: mssql; SQLite;
MongoDB; Redis; Cassandra; DynamoDB; Elasticsearch: opensearch; Snowflake; BigQuery; Redshift; Databricks; ClickHouse; Neo4j;
NoSQL; Spark: apache spark|pyspark; Hadoop; Hive; Kafka: apache kafka; Flink; Airflow; dbt; ETL: elt|data pipelines|data pipeline;
Data warehousing: data warehouse|data warehouses; Data modeling: data modelling|data models; Data analysis: data analytics;
Data visualization: data visualisation; Tableau; Power BI: powerbi; Looker; Microsoft Excel: advanced excel; pandas; NumPy;
Statistics: statistical analysis|statistical modeling; A/B testing: ab testing|a/b tests|experimentation; Machine learning: ml models;
Deep learning: neural networks; PyTorch; TensorFlow; scikit-learn: sklearn; Keras; Computer vision: opencv; NLP: natural language processing;
LLMs: llm|large language models|large language model|generative ai|genai; RAG: retrieval augmented generation|retrieval-augmented generation;
LangChain; Prompt engineering; Vector databases: vector database; MLOps; Reinforcement learning; Recommender systems: recommendation systems;
iOS; Android; SwiftUI; Jetpack Compose; Flutter; Embedded systems: embedded software|firmware; RTOS; FPGA; Verilog: systemverilog; VHDL;
Robotics; ROS; Simulink; CAD; SolidWorks; AutoCAD; PCB design; Signal processing; Control systems; Unity; Unreal Engine;
Cybersecurity: information security|security engineering; Penetration testing; Threat modeling; Cryptography; OAuth: oauth2|saml|oidc;
Identity management: iam; SOC 2; GDPR; HIPAA; Unit testing: unit tests|test-driven development|tdd; Test automation: automated testing;
Selenium; Playwright; Cypress; pytest; Jest; JUnit; Performance optimization: performance tuning; Multithreading: concurrency|multi-threaded;
Code review: code reviews; Mentoring: mentorship|mentor; Agile; Scrum; Kanban; Jira; Confluence; Project management; Program management;
Product management; Technical program management; PMP; Stakeholder management; Risk management; Change management; Roadmaps: roadmap|roadmapping;
Budgeting; Forecasting; Product strategy; User research; Go-to-market: go to market; Requirements gathering: requirements analysis;
Business analysis; Process improvement; Lean; Six Sigma; Supply chain; Procurement; Logistics; Vendor management; Quality assurance;
Figma; UX design: user experience; UI design; Wireframing: wireframes; Prototyping: prototypes; Design systems; Accessibility: wcag|a11y;
Adobe Photoshop: photoshop; Adobe Illustrator; Salesforce; HubSpot; ServiceNow; SAP; NetSuite; Workday HCM; Zendesk; CRM;
SEO; SEM; Google Analytics; Email marketing; Content marketing; Social media marketing; Copywriting; Technical writing;
Account management; Business development; Customer success; Financial modeling: financial modelling; Financial analysis;
Accounting; GAAP; Auditing; Payroll; Recruiting: talent acquisition; Contract negotiation; Data governance; Master data management;
Low-code: low code; RPA: robotic process automation; Blockchain; Solidity; Web3; Simulation; Compilers: compiler; Operating systems
"""
# Words that also mean something else, so only this spelling counts.
_EXACT = {
    "Go": r"(?<![\w.])Go(?=\s*[,/;)|]|\s+(?:or|and)\b|\s*$)(?!-)|(?<=[,/(])\s*Go\b(?!\s+(?:to|live|beyond)\b)",
    "R": r"(?<![\w&.])R(?=\s*[,/;)]|\s+(?:or|and)\b)(?!\s*&)",
    "C": r"(?<![\w&.])C(?=\s*[,/;)]|\s+(?:or|and)\b|/C\+\+)(?![+#])",
    "Swift": r"\bSwift\b", "Spark": r"\bSpark\b", "Helm": r"\bHelm\b", "Lean": r"\bLean\b",
    "Unity": r"\bUnity\b", "Express.js": r"\bExpress\b(?=\s*[,/;)])", "RAG": r"\bRAG\b", "ROS": r"\bROS\b",
    "Rust": r"\bRust\b", "SEM": r"\bSEM\b", "Spring Framework": r"\bSpring\b(?! Boot| Framework)(?=\s*[,/;)])",
    "Microsoft Excel": r"\bExcel\b(?!\s+(?:in|at|as)\b)", "SAP": r"\bSAP\b", "React": r"\bReact\b(?! Native)",
    "CAD": r"\bCAD\b(?!\s*[$\d])", "Flask": r"\bFlask\b",
}
_CASED = {"Go", "Spark", "Helm", "Lean", "Unity", "RAG", "ROS", "Rust", "SEM", "SAP", "React", "CAD", "Flask"}
# Said about every employer ("our recruiting team"): a skill only where the job is about it.
_IF_IN_TITLE = {"Recruiting", "Payroll", "Customer success", "Accessibility", "Auditing"}
# Having one of these shows the other one too.
_IMPLIES = {
    "PostgreSQL": ("SQL",), "MySQL": ("SQL",), "SQL Server": ("SQL",), "SQLite": ("SQL",),
    "Snowflake": ("SQL", "Data warehousing"), "BigQuery": ("SQL", "Data warehousing"),
    "Redshift": ("SQL", "Data warehousing"), "MongoDB": ("NoSQL",), "DynamoDB": ("NoSQL", "AWS"),
    "Cassandra": ("NoSQL",), "PyTorch": ("Machine learning", "Deep learning"),
    "TensorFlow": ("Machine learning", "Deep learning"), "scikit-learn": ("Machine learning",),
    "Keras": ("Machine learning", "Deep learning"), "Deep learning": ("Machine learning",),
    "Kubernetes": ("Docker",), "GitHub Actions": ("CI/CD", "Git"), "Jenkins": ("CI/CD",),
    "GitLab": ("CI/CD", "Git"), "Terraform": ("Infrastructure as code",),
    "CloudFormation": ("Infrastructure as code", "AWS"), "React Native": ("React",),
    "TypeScript": ("JavaScript",), "Next.js": ("React", "JavaScript"), "React": ("JavaScript",),
    "Node.js": ("JavaScript",), "Spring Boot": ("Java", "Spring Framework"), "Django": ("Python",),
    "Flask": ("Python",), "FastAPI": ("Python", "REST APIs"),
    "pandas": ("Python",), "NumPy": ("Python",), "Airflow": ("ETL",), "dbt": ("ETL", "SQL"),
    "Ruby on Rails": ("Ruby",), "Scrum": ("Agile",), "Kanban": ("Agile",), "pytest": ("Unit testing", "Python"),
    "JUnit": ("Unit testing", "Java"), "Jest": ("Unit testing",), "Tableau": ("Data visualization",),
    "Power BI": ("Data visualization",), "Looker": ("Data visualization",), "LangChain": ("LLMs",), "RAG": ("LLMs",),
    "Prometheus": ("Observability",), "Grafana": ("Observability",), "Datadog": ("Observability",),
    "Microservices": ("Distributed systems",), "Kafka": ("Event-driven architecture",),
}


def _build() -> tuple[re.Pattern[str], dict[str, str], dict[str, re.Pattern[str]]]:
    names: dict[str, str] = {}
    exact = dict(_EXACT)
    for entry in " ".join(_SKILLS.split("\n")).split(";"):
        name, _, others = entry.strip().partition(":")
        if name not in _CASED:
            names[name.lower()] = name
        names.update({o.strip(): name for o in others.split("|") if o.strip()})
        if name in _CASED and name not in exact:
            exact[name] = rf"\b{re.escape(name)}\b"
    longest = sorted(names, key=len, reverse=True)
    plain = re.compile(rf"(?<![\w.#+-])(?:{'|'.join(map(re.escape, longest))})(?![\w#+])", re.I)
    return plain, names, {name: re.compile(p) for name, p in exact.items()}


_PLAIN, _NAMES, _CASED_PATTERNS = _build()


def _named(text: str) -> set[str]:
    found = {_NAMES[m.lower()] for m in _PLAIN.findall(text)}
    found |= {name for name, pattern in _CASED_PATTERNS.items() if pattern.search(text)}
    return found


@lru_cache(maxsize=16)
def read_skills(text: str) -> frozenset[str]:
    """The skills a resume names, and those that follow from them."""
    found = _named(" ".join(text.split()))
    for name in list(found):
        found.update(_IMPLIES.get(name, ()))
    return frozenset(found)


_CHOICE = re.compile(r"\bor\b|\bone of\b|\bsuch as\b|\be\.?g\.?\b|\bsimilar\b|\betc\b|\blike\b|\bequivalent\b", re.I)
_WISH = re.compile(r"\bpreferred\b|\bnice[- ]to[- ]have\b|\bbonus\b|\ba (?:big |strong |huge )?plus\b|\bideally\b", re.I)
_YEARS = re.compile(
    r"\b(\d{1,2})\s*(?:(?:-|\u2013|\u2014|to)\s*\d{1,2}\s*)?(?:\+|plus\b|or more\b)?\s*(?:years?|yrs)\b(?!\s+(?:old|ago))",
    re.I)
_ABOUT_EXPERIENCE = re.compile(r"\bexperience\b|\bbackground\b|\bmanaging\b|\bleading\b|\bbuilding\b|\bworking\b", re.I)
_ABOUT_EMPLOYER = re.compile(r"\b(?:we|we've|we\u2019ve|our|company|founded|history)\b", re.I)
_LEADS = re.compile(
    r"\b(?:people|engineering|team|direct) (?:people )?management\b|\bmanaging (?:\w+ )?(?:engineers|people|teams?)\b"
    r"|\b(?:leading|managing) (?:and \w+ )?(?:software |engineering |high[- ]performing )*teams?\b", re.I)
_TECH_LEAD = re.compile(r"\btech(?:nical)? lead\b|\bmentor\b", re.I)
_SOFTWARE = re.compile(r"\bsoftware\b|\bengineer\w*\b|\bdevelop\w*\b|\bprogramming\b|\bcoding\b|\bproduction\b"
                       r"|\bback-?end\b|\bfront-?end\b|\bfull[- ]stack\b", re.I)
_MOST_YEARS = 20                 # more than this is not asked of an applicant


@dataclass(frozen=True)
class Wanted:
    """What a posting asks for."""
    skills: tuple[tuple[frozenset[str], float], ...] = ()     # any of these, and how much it counts
    years: tuple[tuple[str, int], ...] = ()                   # ("total"|"software"|"leading", at least)
    sponsorship: str = "unstated"


@lru_cache(maxsize=4000)
def read_wanted(title: str, description: str) -> Wanted:
    groups: dict[frozenset[str], float] = {}
    years: dict[str, int] = {}
    optional = False
    ignored = _IF_IN_TITLE - _named(title)
    for line in description.split("\n"):
        kind = _heading(line)
        if kind is not None:
            optional = kind
        wish = optional or bool(_WISH.search(line))
        named = _named(line) - ignored
        if named:
            several = [frozenset(named)] if len(named) > 1 and _CHOICE.search(line) else [
                frozenset({name}) for name in named]
            for group in several:
                groups[group] = max(groups.get(group, 0), 0.5 if wish else 1.0)
        if wish:
            continue
        asked = [int(m.group(1)) for m in _YEARS.finditer(line)]
        asked = [n for n in asked if 0 < n <= _MOST_YEARS]
        if not asked or not _ABOUT_EXPERIENCE.search(line) or _ABOUT_EMPLOYER.search(line):
            continue
        what = ("leading" if _LEADS.search(line) and not _TECH_LEAD.search(line)
                else "software" if _SOFTWARE.search(line) else "total")
        years[what] = max(years.get(what, 0), min(asked))     # several in a line are alternatives
    # "Python" on its own says more than "Python, Java or Go".
    single = {next(iter(g)) for g in groups if len(g) == 1}
    skills = tuple((g, w) for g, w in groups.items() if len(g) == 1 or not g & single)
    return Wanted(skills, tuple(sorted(years.items())), read_sponsorship(description))


@dataclass(frozen=True)
class Owner:
    """What is known about the owner."""
    skills: frozenset[str]
    years: Mapping[str, float]                 # total, software, leading; only what is stored
    needs_sponsorship: bool | None = None      # None: not known


@dataclass(frozen=True)
class Fit:
    score: int                                 # 0-100
    level: str                                 # strong | fair | weak
    have: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()              # "A or B" where one of them would do
    years_asked: int | None = None             # where the owner has fewer
    years_have: float | None = None
    years_of: str | None = None
    age_days: int | None = None
    sponsorship: str = "unstated"              # only if it matters to the owner


STRONG, FAIR = 70, 50
_SKILL_POINTS, _YEARS_POINTS, _AGE_POINTS = 60, 25, 15
_SHOWN = 6


def _years_points(asked: Iterable[tuple[str, int]], owner: Owner) -> tuple[float, tuple[str, int, float] | None]:
    """The points, and the requirement that is missed by most."""
    worst: tuple[str, int, float] | None = None
    known = False
    for what, least in asked:
        have = owner.years.get(what)
        if have is None and what == "software":
            have = owner.years.get("total")
        if have is None:
            continue
        known = True
        if have < least and (worst is None or least - have > worst[1] - worst[2]):
            worst = (what, least, have)
    if worst is None:
        # Nothing said, or not comparable: neither for nor against.
        return (1.0 if known else 0.7) * _YEARS_POINTS, None
    short = worst[1] - worst[2]
    return (0.5 if short <= 1 else 0.2 if short <= 2 else 0.0) * _YEARS_POINTS, worst


def _age_points(days: int | None) -> float:
    if days is None:
        return 0.5 * _AGE_POINTS
    return (1.0 if days <= 7 else 0.7 if days <= 30 else 0.3 if days <= 60 else 0.0) * _AGE_POINTS


def fit(wanted: Wanted, owner: Owner, age_days: int | None) -> Fit:
    have: list[str] = []
    missing: list[str] = []
    hit = total = 0.0
    for group, weight in sorted(wanted.skills, key=lambda g: (-g[1], sorted(g[0]))):
        total += weight
        if known := sorted(group & owner.skills):
            hit += weight
            have += [k for k in known if k not in have]
        else:
            missing.append(" / ".join(sorted(group)[:3]))
    # Two neutral votes, so that a posting naming one skill does not count as a full match.
    skill = _SKILL_POINTS * (hit + 1.2) / (total + 2)
    years, short = _years_points(wanted.years, owner)
    score = skill + years + _age_points(age_days)
    if short and short[1] - short[2] > 2:
        score = min(score, STRONG - 1)
    sponsorship = wanted.sponsorship if owner.needs_sponsorship else "unstated"
    if sponsorship == "refused":
        score = min(score, 10)
    whole = max(0, min(100, round(score)))
    level = "strong" if whole >= STRONG else "fair" if whole >= FAIR else "weak"
    return Fit(whole, level, tuple(have[:_SHOWN]), tuple(missing[:_SHOWN]),
               short[1] if short else None, short[2] if short else None, short[0] if short else None,
               age_days, sponsorship)
