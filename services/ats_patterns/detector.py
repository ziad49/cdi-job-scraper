"""ATS detector — classify a redirected URL into known ATS type.

Returns one of:
    'lever' | 'greenhouse' | 'teamtailor' | 'softy_pro' | 'werecruit' | 'taleez'
    | 'workday' | 'successfactors' | 'smartrecruiters' | 'talentsoft' | 'adequasys'
    | 'icims' | 'taleo' | 'beetween' | 'aplitrak' | 'softy' | 'altays' | 'eArcu'
    | 'native_hw' | 'native_apec' | 'native_wtj' | 'francetravail' | 'engagement_jeunes'
    | 'agefiph' | 'talents_handicap' | 'apec_external' | 'unknown'
"""
from __future__ import annotations
from urllib.parse import urlparse
import re

# Pattern → ats_type mapping. First match wins.
ATS_PATTERNS = [
    # Auto-friendly
    (r"jobs\.lever\.co/", "lever"),
    (r"boards\.greenhouse\.io/", "greenhouse"),
    (r"\.teamtailor\.com/", "teamtailor"),
    (r"careers\..*\.com.*teamtailor", "teamtailor"),
    (r"\.softy\.pro/", "softy_pro"),
    (r"\.softy-recrutement\.com/", "softy_pro"),
    (r"careers\.werecruit\.io/", "werecruit"),
    (r"taleez\.com/apply/", "taleez"),
    (r"\.aplitrak\.com/", "aplitrak"),  # CNOUS, ANR pattern
    (r"emploi\.altays-progiciels\.com/", "altays"),
    (r"lindustrie-recrute\.fr/candidat/(postuler|offre)", "lindustrie"),
    (r"fa-.*\.fa\.ocs\.oraclecloud\.com/", "oracle_hcm"),
    (r"recrutement\.groupe-vyv\.fr/", "vyv_native"),

    # Native (handled by their own pattern)
    (r"hellowork\.com/fr-fr/bounce/cv", "native_hw"),
    (r"apec\.fr/candidat/recherche-emploi/postuler", "native_apec"),
    (r"welcometothejungle\.com/fr/companies/.*/jobs/", "native_wtj"),
    (r"engagement-jeunes\.com/fr/detail-offre", "engagement_jeunes"),
    (r"talents-handicap\.com/", "talents_handicap"),
    (r"espace-emploi\.agefiph\.fr/", "agefiph"),
    (r"candidat\.francetravail\.fr/", "francetravail"),
    (r"jobteaser\.com/", "jobteaser"),

    # Heavy ATS (often blocked)
    (r"wd[0-9]*\.myworkdayjobs\.com/", "workday"),
    (r"\.successfactors\.com/", "successfactors"),
    (r"jobs\.smartrecruiters\.com/", "smartrecruiters"),
    (r"oneclick-ui\.smartrecruiters\.com/", "smartrecruiters"),
    (r"\.talent-soft\.com/", "talentsoft"),
    (r"sopra-steria\.talent-soft", "talentsoft"),
    (r"\.adequasys\.com/", "adequasys"),
    (r"\.icims\.com/", "icims"),
    (r"\.taleo\.net/", "taleo"),
    (r"\.beetween\.com/", "beetween"),
    (r"recruitmentplatform\.com/", "eArcu"),
    (r"\.emea3\.recruitmentplatform\.com", "eArcu"),

    # Internal direct on company sites — try generic native
    (r"careers\.thalesgroup\.com/", "thales_careers"),
    (r"recrutement\.cnes\.fr/", "cnes"),
    (r"emploi\.leem\.org/", "leem"),
    (r"jobs\.inria\.fr/", "inria"),
    (r"emploi\.cnrs\.fr/", "cnrs"),
    (r"recrutement\.banque-france\.fr/", "banque_france"),
    (r"recrutement\.axa\.fr/", "axa_native"),
    (r"emploi\.lefigaro\.fr/", "figaro"),
    (r"cadremploi\.fr/", "cadremploi"),
    (r"meteojob\.com/", "meteojob"),
    (r"wizbii\.com/", "wizbii"),
    (r"openclassrooms\.com/fr/job-postings/", "openclassrooms"),
]

# ATS classified by ease for batch auto
EASY_APPLY = {"lever", "greenhouse", "teamtailor", "softy_pro", "werecruit",
              "native_hw", "native_apec", "lindustrie", "aplitrak", "altays",
              "agefiph", "wizbii", "engagement_jeunes", "taleez"}

NEEDS_MAGIC_LINK = {"teamtailor"}  # email-only signup → magic link

HARD_BLOCKED = {"workday", "successfactors", "smartrecruiters", "talentsoft",
                "adequasys", "icims", "taleo", "francetravail", "oracle_hcm"}

NEEDS_VISION = {"thales_careers", "beetween", "eArcu", "axa_native",
                "figaro", "cadremploi", "meteojob"}  # complex but feasible with screenshot+LLM


def detect(url: str) -> str:
    """Return the ATS type for a URL. Defaults to 'unknown'."""
    if not url:
        return "unknown"
    for pattern, ats in ATS_PATTERNS:
        if re.search(pattern, url, re.IGNORECASE):
            return ats
    return "unknown"


def classify(url: str) -> dict:
    """Full classification with action recommendation."""
    ats = detect(url)
    if ats in EASY_APPLY:
        action = "auto_apply"
    elif ats in NEEDS_MAGIC_LINK:
        action = "magic_link"
    elif ats in HARD_BLOCKED:
        action = "faisable_main"
    elif ats in NEEDS_VISION:
        action = "vision_fallback"
    else:
        action = "best_effort"
    return {"url": url, "ats": ats, "action": action}


if __name__ == "__main__":
    import sys
    test_urls = sys.argv[1:] or [
        "https://jobs.lever.co/saagie/abc",
        "https://boards.greenhouse.io/company/jobs/123",
        "https://careers.alteia.teamtailor.com/jobs/abc",
        "https://groupevaleco.softy.pro/offers/206614",
        "https://thales.wd3.myworkdayjobs.com/CareersES/job/abc",
        "https://jobs.smartrecruiters.com/SopraSteria/abc",
        "https://www.hellowork.com/fr-fr/bounce/cv?origin=ResponseOffer",
        "https://www.apec.fr/candidat/recherche-emploi/postuler-a-une-offre.html",
        "https://www.welcometothejungle.com/fr/companies/x/jobs/y",
        "https://random.com/job",
    ]
    for u in test_urls:
        print(f"{classify(u)}")
