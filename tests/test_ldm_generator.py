from pathlib import Path

from services import ldm_generator as ldm


def test_build_template_body_strips_alternance_prefix():
    body = ldm._build_template_body("ACME", "Alternance - 24 mois - Data Scientist H/F")

    # Préfixe "Alternance - N mois/ans -" doit être retiré du titre injecté
    assert "Alternance - 24 mois" not in body
    # Le poste épuré et l'entreprise doivent apparaître dans le corps
    assert "Data Scientist" in body
    assert "ACME" in body
    # Le template générique parle d'alternance et de candidature
    assert "alternance" in body.lower()
    assert "candidature" in body.lower()


def test_generate_ldm_falls_back_to_template_when_gemini_returns_none(monkeypatch, tmp_path):
    monkeypatch.setattr(ldm, "_generate_body_gemini", lambda *args, **kwargs: None)
    monkeypatch.setattr(ldm, "LETTRES_DIR", tmp_path)

    pdf_path, text = ldm.generate_ldm_for_candidature(
        "ACME",
        "Alternance - 24 mois - Data Scientist H/F",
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
