# alternance-scraper

Pipeline de **scraping + scoring + candidature semi-automatique** pour les
offres d'alternance en France. Agrège ~10 sources (France Travail, Welcome to
the Jungle, La Bonne Alternance, HelloWork, Apec, Indeed, RegionsJob, JobTeaser,
LesJeudis, WeLoveDevs + sites carrière directs), score chaque offre avec Gemini,
filtre (taille d'entreprise, géo), stocke dans Notion, et assiste l'envoi de
candidatures via Playwright + lettre de motivation générée dynamiquement.

> Conçu pour être **personnalisable sans toucher au code** : toutes les infos
> candidat passent par `.env` + `profil.md`. Tu peux l'utiliser quel que soit
> ton domaine (data, dev, marketing, cybersécu…) en adaptant `SEARCH_KEYWORDS`.

> 🚀 **Tu utilises Claude Code / Codex ?** Ouvre **`DEMARRAGE.md`** : c'est un
> script d'onboarding pas-à-pas où l'agent t'interviewe pour tout configurer
> (identité, credentials, base Notion, sessions ATS). C'est la voie la plus
> rapide pour démarrer.

---

## Setup en 5 minutes

### Prérequis
- **Python 3.11+** (testé sur 3.11 et 3.12)
- **Node.js 20+** (pour `playwright-cli`)
- **Google Chrome** installé (utilisé en mode DebugProfile pour l'apply)
- Sous Windows : **PowerShell 5.1** (par défaut) suffit ; `bash` via Git Bash
  ou WSL pour `start_browsers.sh`

### 1. Cloner et installer

```bash
git clone <ce-repo> alternance-scraper
cd alternance-scraper

# Dépendances Python
pip install -r requirements.txt
pip install -r requirements-dev.txt   # uniquement pour pytest

# Playwright CLI (Node)
npm install -g @playwright/cli
playwright install chromium
```

### 2. Configurer `.env`

```bash
cp .env.example .env
```

Édite `.env` et renseigne **au minimum** :

| Variable | Comment l'obtenir |
|---|---|
| `CANDIDATE_FULL_NAME`, `CANDIDATE_EMAIL`, `CANDIDATE_PHONE`, `CANDIDATE_CITY` | Tes infos perso (utilisées dans la LDM) |
| `CANDIDATE_CV_PATH`, `CANDIDATE_PLAQUETTE_PATH` | Chemins absolus vers ton CV et ta plaquette d'alternance (PDF) |
| `CANDIDATE_LETTRES_DIR` | Dossier où sauvegarder les LDM générées (créé auto si absent) |
| `FRANCE_TRAVAIL_CLIENT_ID` + `_SECRET` | https://francetravail.io → créer un app, scope `o2dsoffre api_offresdemploiv2` |
| `GCP_PROJECT_ID` | Console GCP → un projet avec Vertex AI activé. Auth locale : `gcloud auth application-default login` |
| `NOTION_API_KEY` | https://www.notion.so/my-integrations → "New integration", copier le token |
| `NOTION_DATABASE_ID` | UUID de ta base Notion d'offres. Crée la base avec colonnes : `Entreprise` (Title), `Link` (URL), `Statut` (Select : À postuler / En attente / Refus / Plus dispo), `Notes` (Text), `Description de l'offre` (Text), `Score` (Number) |
| `SEARCH_KEYWORDS` | CSV de mots-clés pour France Travail. Défaut = data/IA. Adapte à ton domaine. |

Variables **optionnelles** :
- `SENDGRID_API_KEY` + `EMAIL_FROM` + `EMAIL_TO` : pour le résumé email quotidien
- `GMAIL_APP_PASSWORD` + `GMAIL_USER` : pour la lecture IMAP des OTP automatiques
- `CANDIDATE_PORTFOLIO_URL`, `CANDIDATE_LINKEDIN_URL` : pour les formulaires ATS

### 3. Personnaliser `profil.md`

```bash
cp profil.example.md profil.md
```

Édite `profil.md` et remplace **chaque** `{{PLACEHOLDER}}` par tes vraies infos
(formation, expériences, compétences, langues, projets). Ce fichier est injecté
tel quel dans le prompt Gemini qui génère la LDM — plus c'est précis et
factuel, meilleure sera la lettre.

### 4. Premier run (dry-run, sans toucher Notion)

```bash
python main.py --dry-run
```

Tu devrais voir les offres scrapées + scores Gemini sans qu'aucune ne soit
insérée dans Notion. Si OK :

```bash
python main.py                      # production : scrape + insert Notion + email
python serve_dashboard.py           # dashboard local sur http://localhost:8000
```

### 5. Lancer une session de candidatures

```bash
# Lance Chrome DebugProfile + attache les sessions playwright-cli
bash start_browsers.sh claude       # ou: bash start_browsers.sh codex

# Dans une conversation avec Claude Code / Codex, dis simplement :
postule
```

L'agent suit alors le flow décrit dans `AGENTS.md` : claim une offre, navigue,
détecte l'ATS, génère la LDM, remplit le formulaire, prend un screenshot, et
**s'arrête pour ta validation avant chaque submit**.

---

## Architecture résumée

```
main.py
 └─ scrapers/{france_travail,wttj,labonnealternance,hellowork,apec,
              indeed,regionsjob,jobteaser,lesjeudis,welovedevs,
              direct_companies/}.py
     └─ services/gemini_scorer.py     ── scoring Gemini (batch, seuil configurable)
     └─ services/company_size_filter.py ── filtre taille d'entreprise
     └─ services/geo_filter.py         ── filtre géographique (régions ciblées)
     └─ utils/deduplicator.py          ── dédup par URL/signature
         └─ services/notion_client.py  ── insert si score >= seuil

pipeline.py / helpers.py            ── workflow de candidature
 └─ services/ldm_generator.py        ── LDM PDF + texte via Gemini + profil.md
 └─ services/ats_patterns/           ── patterns par ATS (Lever, Greenhouse,
 │                                       Taleez, werecruit, Aplitrak, Softy…)
 └─ services/ats_agent.py            ── helpers de remplissage (Workday, Phenom, LBA…)
 └─ services/auth_store.py           ── catalogue + détection de sessions ATS
 └─ services/apply_locks.py          ── lock atomique pour multi-agent
 └─ services/submissions.py          ── compteur/ledger des candidatures
 └─ playwright-cli (CDP)             ── navigation + form filling
```

Détails complets : `DEMARRAGE.md` (onboarding), `CLAUDE.md` (agent IA),
`AGENTS.md` (règles ops par ATS).

---

## Vérification

```bash
pytest                        # tous les tests doivent passer
python main.py --dry-run      # smoke test sans effets de bord
```

---

## Sécurité / fichiers gitignorés

Ces dossiers/fichiers contiennent des données personnelles ou des secrets et
sont **gitignorés** par défaut — assure-toi qu'ils ne fuient pas si tu push :

- `.env` (secrets, identité)
- `profil.md` (CV textuel)
- `APIs/`, `*.pem`, `*.key`, `service-account*.json`, `credentials*.json`
- `infos/CV*.pdf`, `infos/Plaquette*.pdf`, `LDM_*.pdf`, `CV_*.pdf`
- `candidatures/` (snapshots de candidatures envoyées)
- `spotter/auth/`, `spotter/profiles/` (cookies + profils Chrome connectés à WTTJ/HelloWork/…)
- `logs/`, `.apply-state/`, `.apply-locks/`, `.playwright-cli*/`
- `dashboard_data.json`, `geo_cache.json`

### Purge complète des données runtime (optionnel)

Pour repartir de zéro côté sessions + logs + candidatures locales :

```bash
rm -rf spotter/auth spotter/profiles logs .apply-state .apply-locks \
       .playwright-cli .playwright-cli-* candidatures dashboard_data.json
```

---

## Reprendre un repo cloné depuis un autre utilisateur

Le repo est conçu pour être réutilisable sans modification de code. Si tu
récupères ce repo d'un précédent utilisateur :

1. Vérifie qu'aucun `.env` ni `profil.md` n'a été committé par erreur
   (`git log --all -- .env profil.md`).
2. Suis les étapes 2 et 3 ci-dessus avec **tes** infos.
3. Adapte `SEARCH_KEYWORDS` dans `.env` à ton domaine.
4. Crée ta propre base Notion et mets son ID dans `NOTION_DATABASE_ID`.
5. Si tu utilises Claude Code / Codex : lis `CLAUDE.md` — il guide l'agent
   pour qu'il te demande tes infos s'il détecte que `.env` ou `profil.md`
   sont manquants.

---

## Déploiement GCP (optionnel)

Le scraping périodique tourne aussi en Cloud Function :

```powershell
.\deploy_full.ps1
gcloud functions logs read job-scraper-alternance --gen2 --region=europe-west1 --limit=50
```

Voir `deploy.sh` / `deploy_full.ps1` pour la config exacte.

---

## Liens

- `DEMARRAGE.md` — **script d'onboarding pas-à-pas** (l'agent t'interviewe pour tout configurer)
- `CLAUDE.md` — onboarding / règles de comportement pour l'agent IA (Claude / Codex)
- `AGENTS.md` — règles ops détaillées (commandes par ATS, gotchas, sessions playwright)
- `.env.example` — toutes les variables d'environnement disponibles
- `profil.example.md` — template du profil candidat
