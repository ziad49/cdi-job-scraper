from pathlib import Path

from services import ldm_generator as ldm


CURRENT_PROFILE = """## Objectif
Élève ingénieur en dernière année, en recherche d’un CDI en développement logiciel.

## Expériences professionnelles
### Ingénieur Développement Logiciel | Orange Innovation
*Avril 2026 – Septembre 2026*
- Modernisation d’une application Java/JEE.
- Développement JavaScript et tests fonctionnels.

## Expertises actuelles
### Développement Web
HTML, CSS, JavaScript, React
### Back-end
Java, Node.js, Express.js
"""


def test_build_template_body_uses_current_profile(monkeypatch):
    monkeypatch.setattr(ldm, "_load_profile_text", lambda: CURRENT_PROFILE)
    body = ldm._build_template_body("ACME", "Développeur Full-Stack H/F")

    assert "Développeur Full-Stack" in body
    assert "ACME" in body
    assert "Orange Innovation" in body
    assert "React" in body
    assert "alternance" not in body.lower()


def test_generate_ldm_falls_back_to_template_when_gemini_returns_none(monkeypatch, tmp_path):
    monkeypatch.setattr(ldm, "_generate_body_gemini", lambda *args, **kwargs: None)
    monkeypatch.setattr(ldm, "_load_profile_text", lambda: CURRENT_PROFILE)
    monkeypatch.setattr(ldm, "LETTRES_DIR", tmp_path)

    pdf_path, text = ldm.generate_ldm_for_candidature(
        "ACME",
        "Développeur Full-Stack H/F",
        ville="Paris",
        description="",
    )

    assert pdf_path.exists()
    assert pdf_path.parent == tmp_path / "ACME"
    assert "Madame, Monsieur" in text
    assert "Je vous prie d'agréer" in text


def test_generate_ldm_uses_gemini_body_when_available(monkeypatch, tmp_path):
    monkeypatch.setattr(ldm, "_generate_body_gemini", lambda *args, **kwargs: "Custom body")

    output = tmp_path / "custom.pdf"
    pdf_path, text = ldm.generate_ldm(
        "ACME",
        "Data Scientist",
        ville="Paris",
        description="Full description",
        output_path=output,
    )

    assert pdf_path == output
    assert pdf_path.exists()
    assert "Custom body" in text
