from pathlib import Path

from services import gemini_scorer
from services import ldm_generator


ROOT = Path(__file__).resolve().parent.parent


def test_real_profile_matches_current_cv_and_removes_old_experience():
    profile = (ROOT / "profil.md").read_text(encoding="utf-8")

    for expected in (
        "Orange Innovation",
        "Card Management System",
        "ISEN Brest",
        "Portfolio Web Full-Stack en React",
        "BUTEL SARL",
        "ISEN Nantes",
        "Node.js",
        "Express.js",
        "Jest",
        "Supertest",
        "Nock",
        "Jenkins",
        "Kotlin",
        "STM32",
        "Bureau des Sports",
        "Espagnol : B1",
    ):
        assert expected in profile

    for removed in ("IBM Maroc", "ESAIP", "INFRAPRO", "QHSE"):
        assert removed not in profile


def test_scorer_loads_configured_profile_and_refreshes_it(monkeypatch, tmp_path):
    profile_path = tmp_path / "current-profile.md"
    profile_path.write_text("Profil actuel : React et Node.js", encoding="utf-8")
    monkeypatch.setattr(gemini_scorer.config, "CANDIDATE_PROFILE_PATH", str(profile_path))
    monkeypatch.setattr(gemini_scorer, "_profil_cache", None)
    monkeypatch.setattr(gemini_scorer, "_profil_cache_key", None)

    assert gemini_scorer._load_profil() == "Profil actuel : React et Node.js"

    profile_path.write_text("Profil actuel : Java/JEE et Jenkins", encoding="utf-8")
    # Force an mtime change even on filesystems with coarse timestamp precision.
    stat = profile_path.stat()
    profile_path.touch()
    profile_path.chmod(stat.st_mode)
    monkeypatch.setattr(gemini_scorer, "_profil_cache_key", None)
    assert gemini_scorer._load_profil() == "Profil actuel : Java/JEE et Jenkins"


def test_scoring_prompt_uses_profile_instead_of_old_hardcoded_candidate(monkeypatch):
    current = "Orange Innovation | React | Node.js | Jenkins | BUTEL SARL"
    monkeypatch.setattr(gemini_scorer, "_load_profil", lambda: current)

    prompt = gemini_scorer._build_batch_system_prompt()

    assert current in prompt
    for obsolete in ("IBM Maroc", "ESAIP", "INFRAPRO"):
        assert obsolete not in prompt


def test_ldm_prompt_and_fallback_use_current_profile_only(monkeypatch):
    current = """## Objectif
Recherche d’un CDI en développement logiciel.
## Expériences professionnelles
### Ingénieur Développement Logiciel | Orange Innovation
- Modernisation du Card Management System.
- Tests fonctionnels avec Java/JEE.
## Expertises actuelles
### Frameworks & Back-end
React, Node.js, Express.js, Jenkins
"""
    monkeypatch.setattr(ldm_generator, "_load_profile_text", lambda: current)

    rendered_prompt = ldm_generator._LDM_SYSTEM_PROMPT.replace(
        "{{CANDIDATE_PROFILE}}", ldm_generator._load_profile_text()
    )
    fallback = ldm_generator._build_template_body("ACME", "Développeur logiciel")

    assert current in rendered_prompt
    assert "Orange Innovation" in fallback
    assert "React" in fallback
    for obsolete in ("IBM Maroc", "ESAIP", "INFRAPRO"):
        assert obsolete not in rendered_prompt
        assert obsolete not in fallback


def test_public_profile_example_is_generic_and_cdi_oriented():
    example = (ROOT / "profil.example.md").read_text(encoding="utf-8")

    assert "{{PRÉNOM NOM}}" in example
    assert "prenom.nom@example.com" in example
    assert "{{CDI à temps plein}}" in example
    assert "Ziad" not in example
    assert "FREIJ" not in example
