"""Direct-companies scraper.

Découvre des offres d'alternance IA/Data sur les sites propres de PME
françaises (sans passer par WTTJ/HW/Apec/Indeed/FranceTravail/LBA).

Pipeline (chacun phase = module idempotent + reprenable) :
    seed     → liste (entreprise, domaine) depuis Sirene + curated
    enrich   → résout le domaine web manquant via DuckDuckGo
    crawler  → robots.txt + sitemap + path probing + heuristique HTML
    extractor→ Gemini Flash : extraction structurée des offres pertinentes
    pipeline → orchestrateur asyncio + state SQLite reprenable + Notion sink

CLI :
    py -m scrapers.direct_companies seed --naf 62.01Z --max 5000
    py -m scrapers.direct_companies enrich
    py -m scrapers.direct_companies crawl
    py -m scrapers.direct_companies extract
    py -m scrapers.direct_companies push
    py -m scrapers.direct_companies all     # tout en une commande
"""
