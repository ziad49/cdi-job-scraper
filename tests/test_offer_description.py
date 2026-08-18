from services import offer_description as od


class FakeResponse:
    def __init__(self, *, status_code=200, text="", url="https://example.com"):
        self.status_code = status_code
        self.text = text
        self.content = text.encode("utf-8")
        self.url = url


def test_fetch_offer_description_result_extracts_json_ld_description(monkeypatch):
    html = """
    <html>
      <head>
        <script type="application/ld+json">
        {
          "@context": "https://schema.org",
          "@type": "JobPosting",
          "description": "<div><p>Mission: construire des pipelines data pour industrialiser le reporting et l'analyse.</p><p>Profil: Python, SQL, data visualisation, et expérience analytique.</p><p>Vous collaborerez avec les équipes métier et la direction technique pour livrer des tableaux de bord fiables.</p><button>Postuler</button><div>Voir plus</div></div>"
        }
        </script>
      </head>
      <body><main>ignored</main></body>
    </html>
    """

    monkeypatch.setattr(od.requests, "get", lambda *args, **kwargs: FakeResponse(text=html))

    result = od.fetch_offer_description_result("https://example.com/job")

    assert result.unavailable is False
    assert result.reason == "fetched"
    assert "Mission: construire des pipelines data" in result.description
    assert "Profil: Python, SQL" in result.description
    assert "expérience analytique" in result.description
    assert "Postuler" not in result.description
    assert "Voir plus" not in result.description


def test_fetch_offer_description_result_marks_unavailable_from_page_text(monkeypatch):
    html = "<html><body>This job is no longer available</body></html>"
    monkeypatch.setattr(od.requests, "get", lambda *args, **kwargs: FakeResponse(text=html))

    result = od.fetch_offer_description_result("https://example.com/job")

    assert result.unavailable is True
    assert result.reason == "unavailable-marker"
    assert result.description == ""


def test_fetch_offer_description_result_uses_browser_render_fallback(monkeypatch):
    html = "<html><body>JavaScript is disabled</body></html>"
    rendered = """
    Panneau de gestion des cookies
    À propos de l’entreprise
    Architecte du futur, Dassault Aviation est un groupe français qui conçoit et fabrique des avions.
    Description des activités significatives de l'emploi :
    Localisation France, Ile de France
    Domaine professionnel / métier Management et pilotage
    Mission: vous contribuerez à la refonte du référentiel qualité.
    Profil: alternance, Python, analyse, rigueur, curiosité.
    """

    monkeypatch.setattr(od.requests, "get", lambda *args, **kwargs: FakeResponse(status_code=202, text=html))
    monkeypatch.setattr(
        od,
        "_render_page_with_playwright",
        lambda url, timeout=30000: (url, rendered),
    )

    result = od.fetch_offer_description_result("https://www.lindustrie-recrute.fr/candidat/offre/123")

    assert result.blocked is False
    assert result.reason == "browser-rendered"
    assert "Dassault Aviation" in result.description
    assert "Description des activités significatives de l'emploi" in result.description


def test_fetch_offer_description_result_marks_blocked_challenge(monkeypatch):
    html = "<html><body>Just a moment... Enable JavaScript and cookies to continue</body></html>"
    monkeypatch.setattr(od.requests, "get", lambda *args, **kwargs: FakeResponse(status_code=403, text=html))

    result = od.fetch_offer_description_result("https://www.directemploi.com/candidatOffre/123")

    assert result.blocked is True
    assert result.reason == "blocked-http-403"
    assert result.description == ""
