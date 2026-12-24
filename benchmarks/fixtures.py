"""Deterministic, multilingual synthetic job fixtures for benchmarks.

All records use ``*.invalid`` URLs, synthetic company names and repeatable
pseudo-random text. No real marketplace, network endpoint or production file
is ever referenced.
"""

from __future__ import annotations

import json
from pathlib import Path

# 7 direct file-backed platforms (matching app.adapters.sources.scraper_file).
PLATFORMS = (
    "LinkedIn",
    "Wuzzuf",
    "Mostaql",
    "Kafiil",
    "Freelancer",
    "Nafezly",
    "Upwork",
)

EN_PARAGRAPHS = (
    "Senior backend engineer required to design resilient, low-latency services "
    "for a high-throughput marketplace. You will own Python services, PostgreSQL "
    "schemas, Redis queues, observability dashboards and incident response. "
    "Strong experience with asynchronous I/O, idempotent job processing and "
    "bounded concurrency is essential. We offer remote-first collaboration, "
    "documented architecture and a predictable release cadence.",
    "We are looking for a full-stack product engineer to build polished Arabic "
    "and English interfaces, integrate payment providers and improve conversion "
    "across mobile and web clients. Responsibilities include code review, "
    "automated testing, database tuning and mentoring junior engineers.",
    "Data platform role: build incremental ETL pipelines, validate event "
    "schemas, maintain warehouse models and deliver reliable analytics for "
    "operations and finance. Familiarity with batch/backfill strategies and "
    "data-quality alerting is a plus.",
)

AR_PARAGRAPHS = (
    "مطلوب مهندس برمجيات متخصص في تطوير الخدمات الخلفية باستخدام لغة بايثون "
    "وقواعد بيانات PostgreSQL وRedis، مع خبرة في تصميم الأنظمة القابلة للتوسع "
    "ومعالجة المهام بشكل غير متزامن وموثوق. يشمل العمل مراجعة الكود، تحسين "
    "الأداء، كتابة الاختبارات الآلية، والتعاون مع فريق المنتج عن بُعد.",
    "نبحث عن مطور واجهات أمامية لإ building تطبيقات عربية وإنجليزية متجاوبة "
    "باستخدام TypeScript وReact، مع الاهتمام بتجربة المستخدم، إمكانية الوصول، "
    "وسرعة التحميل. خبرة في أنظمة التصميم والاختبارات التلقائية ميزة إضافية.",
    "وظيفة بدوام كامل لتطوير تطبيقات الهاتف المحمول، إدارة دورة حياة الإصدارات، "
    "التكامل مع واجهات برمجة التطبيقات، وضمان استقرار الخدمة على networks "
    "differentة مع الالتزام بمعايير الأمان والخصوصية.",
)

MIXED_PARAGRAPHS = (
    "Hybrid role / دور مختلط: Lead the backend migration to event-driven workers "
    "وتقديم تقارير أداء أسبوعية للفريق. Must be comfortable with Python asyncio, "
    "PostgreSQL indexing and Redis streams / والتعامل مع مهام إعادة المحاولة "
    "without losing idempotency. Documentation in Arabic and English is welcome.",
    "Freelance AI/ML engagement — بناء خط أنابيب لتقييم جودة التصنيف الآلي "
    "using LLM guardrails, deterministic prompts and evaluation datasets. "
    "Deliverables include benchmarks, reproducible notebooks / دفاتر قابلة "
    "لإعادة التشغيل, and a short deployment runbook.",
)

LANG_POOLS = {
    "en": EN_PARAGRAPHS,
    "ar": AR_PARAGRAPHS,
    "mixed": MIXED_PARAGRAPHS,
}

TITLES = (
    "Senior Backend Engineer",
    "مهندس برمجيات أول",
    "Full-Stack Product Engineer / مهندس متكامل",
    "Data Pipeline Specialist",
    "Mobile App Developer (Flutter)",
    "AI Classification Consultant",
    "DevOps & Reliability Engineer",
)

COMPANIES = (
    "Northwind Labs",
    "مؤسسة النور الرقمية",
    "Atlas Systems",
    "شركة الأفق للتقنية",
    "Cedar Analytics",
)


def make_description(length: int, language: str, seed: int = 0) -> str:
    """Return deterministic multilingual text of exactly ``length`` chars."""
    if length <= 0:
        return ""
    pool = LANG_POOLS[language]
    chunks = []
    total = 0
    i = 0
    while total < length:
        paragraph = pool[(seed + i) % len(pool)]
        chunks.append(paragraph)
        total += len(paragraph) + 2
        i += 1
    text = "\n\n".join(chunks)
    return text[:length]


def platform_domain(platform: str) -> str:
    return platform.lower() + ".invalid"


def make_record(
    index: int,
    platform: str,
    *,
    desc_len: int = 480,
    language: str = "mixed",
    discovered_ts: float = 0.0,
) -> dict:
    """Build one snapshot-shaped record with a synthetic discovery timestamp."""
    title = TITLES[index % len(TITLES)]
    company = COMPANIES[(index // 7) % len(COMPANIES)]
    description = make_description(desc_len, language, seed=index)
    url = f"https://{platform_domain(platform)}/jobs/view/{index}"
    return {
        "title": title,
        "description": description,
        "raw_text": f"{title}\n\n{description}",
        "source": platform,
        "url": url,
        "company": company,
        # Extra metadata ignored by FileJobSource.normalize() and used by the
        # harness to derive deterministic discovery-to-publish latency.
        "_discovered_ts": discovered_ts,
    }


def upwork_record(index: int, *, desc_len: int = 600, discovered_ts: float = 0.0) -> dict:
    """Upwork's legacy snapshot shape (Link/Title/Description/Source/Platform)."""
    description = make_description(desc_len, "mixed", seed=index)
    return {
        "Title": TITLES[index % len(TITLES)],
        "Description": description,
        "Company": COMPANIES[(index // 7) % len(COMPANIES)],
        "Platform": "Upwork",
        "Source": "Upwork",
        "Link": f"https://{platform_domain('Upwork')}/projects/{index}",
        "url": f"https://{platform_domain('Upwork')}/projects/{index}",
        "_discovered_ts": discovered_ts,
    }


def write_json(path: Path, payload) -> int:
    """Write a fixture outside the measured window; return bytes written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload, ensure_ascii=False)
    path.write_text(raw, encoding="utf-8")
    return len(raw.encode("utf-8"))


def make_claims(count: int, *, start: int = 0, claimed_at: float = 1_700_000_000.0) -> dict:
    """Build synthetic ``_cross_source_seen`` state claims."""
    return {
        f"project-{i:07d}": {
            "job_uuid": f"job-uuid-{i:07d}",
            "claimed_at": claimed_at,
        }
        for i in range(start, start + count)
    }
