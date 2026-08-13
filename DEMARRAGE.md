# 🚀 DÉMARRAGE — Script d'onboarding pour l'agent IA

> **Tu es l'agent IA (Claude Code / Codex / autre) qui démarre sur ce repo pour
> un nouvel utilisateur.** Ce fichier est ta procédure d'installation guidée.
> Déroule-le **phase par phase, dans l'ordre**, en interviewant l'utilisateur.
> Ne lance jamais de scraping ni de candidature tant que les phases 1 à 4 ne
> sont pas terminées.

## Ce que fait ce projet (résumé 30 secondes à donner à l'utilisateur)

Un pipeline en 3 temps pour chercher une **alternance / un stage** en France :

1. **Scrape** — `python main.py` collecte les offres sur ~10 sources (France
   Travail, Welcome to the Jungle, HelloWork, Apec, La Bonne Alternance, Indeed,
   RegionsJob, JobTeaser, LesJeudis, WeLoveDevs + sites carrière directs).
2. **Score** — chaque offre est notée par Gemini selon le profil du candidat,
   dédupliquée, filtrée (taille d'entreprise, géo), et rangée dans Notion.
3. **Candidate** — sur demande (« postule »), l'agent remplit les formulaires
   avec **Playwright**, génère une lettre de motivation personnalisée par
   Gemini, et soumet **après validation humaine**.

---

## ✅ Vérification préalable

Regarde si ces deux fichiers existent à la racine :

```bash
ls .env profil.md 2>/dev/null
```

- **Les deux existent et sont remplis** → l'utilisateur est déjà configuré.
  Saute directement à la **Phase 8 (test)**.
- **Absents** → déroule tout depuis la Phase 1.

```bash
cp .env.example .env
cp profil.example.md profil.md
```

---

## 📋 PHASE 1 — Interview identité

Pose ces questions à l'utilisateur **une par une** (ou en petits groupes), puis
écris les réponses dans `.env`. Ne devine jamais une valeur : si l'utilisateur
ne sait pas, laisse vide et note-le.

| # | Question à poser | Variable `.env` |
|---|------------------|-----------------|
| 1 | Ton prénom et nom ? | `CANDIDATE_FULL_NAME`, `CANDIDATE_FIRST_NAME`, `CANDIDATE_LAST_NAME` |
| 2 | Ton email de contact (celui que verront les recruteurs) ? | `CANDIDATE_EMAIL` |
| 3 | Ton numéro de téléphone (format `+33 6 …`) ? | `CANDIDATE_PHONE` |
| 4 | Ta ville actuelle ? | `CANDIDATE_CITY` |
| 5 | Ton adresse postale complète ? *(optionnel — beaucoup préfèrent ne pas la mettre sur la LDM ; demande s'il veut l'inclure)* | `CANDIDATE_ADDRESS` |
| 6 | Ton URL LinkedIn ? | `CANDIDATE_LINKEDIN_URL` |
| 7 | Un portfolio / site / GitHub à mettre en avant ? | `CANDIDATE_PORTFOLIO_URL` |

> ⚠️ **Confidentialité** : ne mets l'adresse postale nulle part si l'utilisateur
> ne le demande pas explicitement. Ne commit JAMAIS `.env` (il est gitignoré).

Ensuite, fais remplir **`profil.md`** (copie de `profil.example.md`). C'est le
document le plus important : Gemini l'utilise pour scorer les offres ET rédiger
chaque lettre de motivation. Interviewe l'utilisateur sur :

- **Formation** : école actuelle, année, spécialité ; diplômes précédents (prépa,
  BUT, licence…), lycée si pertinent.
- **Type de contrat recherché** : alternance / apprentissage / pro / stage,
  durée, date de rentrée, rythme (ex. « 3 sem. entreprise / 1 sem. école »).
- **Expériences** : stages, jobs, projets perso, entrepreneuriat — avec la stack
  technique réelle utilisée. Plus c'est factuel, meilleure est la LDM.
- **Compétences** : langages, frameworks, outils, méthodes (Agile/Scrum…).
- **Langues** : niveau réel (natif / B2 / TOEIC…).
- **Mobilité géographique** : régions/villes acceptées, préférences.
- **⚠️ Interdiction d'inventer des chiffres** : note dans `profil.md` si
  l'utilisateur n'a pas de métriques (clients, %, ROI). La LDM restera
  qualitative plutôt que d'halluciner des résultats.

Plus `profil.md` est précis, plus le scoring et les lettres seront pertinents.

---

## 🔑 PHASE 2 — Credentials API

Pour chaque service, explique à l'utilisateur **où** récupérer la clé, attends
qu'il te la donne, puis écris-la dans `.env`. **Ne mets jamais ces secrets dans
le code, un commit, ou un message.**

### 2.1 — Gemini (obligatoire : scoring + lettres)
Le plus simple : une clé API directe.
1. Va sur **https://aistudio.google.com/apikey**
2. « Create API key » → copie la clé
3. → `GEMINI_API_KEY` dans `.env`

*(Alternative entreprise : Vertex AI via `GCP_PROJECT_ID` + `gcloud auth
application-default login`. Ne configure ça que si l'utilisateur déploie sur GCP.)*

### 2.2 — Notion (obligatoire : stockage des offres)
1. Crée une intégration : **https://www.notion.so/my-integrations** → « New
   integration » → copie le **Internal Integration Secret** → `NOTION_API_KEY`.
2. La base de données est créée à la **Phase 3**.

### 2.3 — Gmail App Password (recommandé : lecture des OTP de candidature)
Sert à lire automatiquement les codes de vérification reçus par email pendant
les candidatures.
1. Active la **2FA** sur le compte Google.
2. **https://myaccount.google.com/apppasswords** → génère un mot de passe d'app
   (16 caractères) → `GMAIL_APP_PASSWORD`. Mets aussi `GMAIL_USER` si l'adresse
   IMAP diffère de `CANDIDATE_EMAIL`.

### 2.4 — France Travail API (optionnel : une source de plus)
1. **https://francetravail.io** → crée une appli → souscris à l'API « Offres
   d'emploi v2 ».
2. → `FRANCE_TRAVAIL_CLIENT_ID` + `FRANCE_TRAVAIL_CLIENT_SECRET`.

### 2.5 — Anthropic / Groq (optionnels)
- `ANTHROPIC_API_KEY` (https://console.anthropic.com) — agent de candidature
  « vision » avancé.
- `GROQ_API_KEY` (https://console.groq.com) — fallback de scoring rapide.

### 2.6 — Mot de passe ATS dédié (recommandé pour les candidatures)
Certains ATS (Workday, SuccessFactors, werecruit…) exigent de **créer un
compte**. Demande à l'utilisateur de choisir un **mot de passe fort et dédié** à
la recherche d'alternance → `ATS_DEFAULT_PASSWORD`. (Ne réutilise jamais un mot
de passe perso important.)

---

## 🗂️ PHASE 3 — Bases de données Notion

Le pipeline a besoin d'une (ou deux) base(s) Notion. Tu peux les créer
automatiquement :

```bash
python scripts/notion_create_pipeline_db.py   # crée la base + ses colonnes
```

Si l'utilisateur préfère créer la base à la main, voici le **schéma exact** à
reproduire (une page Notion → « Table ») :

| Propriété | Type | Valeurs (pour les select) |
|-----------|------|---------------------------|
| `Entreprise` | Title | — |
| `Poste` | Text | — |
| `Link` | URL | — |
| `Ville` | Text | — |
| `Statut` | Select | `À postuler`, `Postulée`, `Refusée`, `Expirée` |
| `Type de contrat` | Select | `Alternance`, `Apprentissage`, `Stage` |
| `Taille entreprise` | Select | `Startup`, `PME`, `ETI`, `Grande`, `Inconnue` |
| `Date` | Date | — |
| `Notes` | Text | — |

Puis **partage la base avec l'intégration** : sur la page Notion, bouton
« ••• » → « Connexions » → ajoute ton intégration. Sans ça, l'API renvoie 404.

Récupère l'**UUID** de la base (le hash dans son URL) → `NOTION_DATABASE_ID`
(et `NOTION_PIPELINE_DB_ID` si tu utilises deux bases distinctes).

Vérifie la connexion :
```bash
python -c "from services.notion_client import ping; ping()"   # doit réussir
```

---

## 📎 PHASE 4 — Fichiers de candidature

Demande à l'utilisateur les **chemins absolus** de ses documents et écris-les
dans `.env` :

- `CANDIDATE_CV_PATH` — son CV (PDF). Conseil : un CV « visuel » pour les PME et
  un CV « ATS » texte pour les grands groupes (voir AGENTS.md).
- `CANDIDATE_PLAQUETTE_PATH` — la plaquette alternance de son école (optionnel
  mais demandé par certains ATS).
- `CANDIDATE_LETTRES_DIR` — dossier où ranger les LDM générées (créé tout seul).

> Ces fichiers restent **hors du repo** (gitignorés). On ne stocke que des
> chemins, jamais les PDF eux-mêmes.

---

## 🔎 PHASE 5 — Paramètres de recherche

Adapte le scraping au domaine de l'utilisateur (dans `.env`) :

- `SEARCH_KEYWORDS` — mots-clés séparés par virgules (ex. data/IA par défaut ;
  adapter pour cybersécu, dev web, marketing, etc.).
- `SCORE_THRESHOLD` — seuil de pertinence (0-100, défaut 55).
- `MAX_OFFERS_PER_SOURCE`, `MAX_OFFER_AGE_DAYS` — volume et fraîcheur.

Si l'utilisateur a une **préférence géographique** (ex. « Sud de la France »),
ouvre `services/geo_filter.py` : c'est une carte département → villes. Garde les
régions voulues, retire les autres. Le filtre taille d'entreprise est dans
`services/company_size_filter.py` (`KNOWN_SMALL` = structures à exclure, ex. ses
propres side-projects).

---

## 🍪 PHASE 6 — Sessions pré-loggées sur les ATS (pour candidater)

Pour candidater automatiquement, l'agent réutilise des **cookies de sessions où
l'utilisateur s'est déjà connecté** (WTTJ, HelloWork, Apec, et les ATS type
Workday/Lever/SmartRecruiters…). Ces sessions vivent dans `spotter/auth/`
(gitignoré).

1. Lance les navigateurs de travail :
   ```bash
   bash start_browsers.sh        # ouvre les profils Chrome de debug
   ```
2. Pour chaque site, l'utilisateur se connecte **manuellement** une fois, puis
   tu sauvegardes la session :
   ```bash
   python scripts/refresh_auth.py --site wttj      # ouvre, attend la connexion, sauve
   python scripts/save_auth.py --site hellowork    # variante de sauvegarde
   ```
   Catalogue des sites connus : `services/auth_store.py`.
3. Vérifie la fraîcheur des sessions :
   ```bash
   python scripts/check_auth.py
   ```

> ⚠️ **Jamais de connexion automatique en dur.** L'utilisateur saisit ses
> identifiants lui-même ; on ne fait que sauvegarder/recharger le cookie. Ne
> stocke aucun mot de passe de site dans le code.

---

## 🧪 PHASE 7 — Test à blanc

```bash
pip install -r requirements.txt        # dépendances Python
python -m playwright install chromium  # navigateur Playwright
pytest                                 # la suite de tests doit passer
python main.py --dry-run               # scrape + score SANS écrire dans Notion
```

Si le dry-run remonte des offres scorées cohérentes avec le profil → tout est
prêt.

---

## ▶️ PHASE 8 — Première vraie session

```bash
python main.py                  # scrape → score → insère dans Notion → email
python serve_dashboard.py       # dashboard local pour trier les offres
```

Puis, quand l'utilisateur dit **« postule »**, suis le workflow de candidature
détaillé dans **`AGENTS.md`** (claim → détection ATS → LDM → remplissage
Playwright → screenshot → `pre_submit_gate.py` → validation humaine → submit).

---

## 📚 Pour aller plus loin

- **`CLAUDE.md`** — règles de comportement de l'agent (à lire en début de session).
- **`AGENTS.md`** — workflow de candidature détaillé, par ATS, commandes exactes.
- **`README.md`** — vue d'ensemble + architecture.
- **`.env.example`** — toutes les variables de configuration commentées.
- **`profil.example.md`** — template du profil candidat.

## 🔒 Règles d'or (rappel)

1. **Aucune info perso en dur** dans le code/doc/commit — tout passe par `.env`
   et `profil.md` (gitignorés).
2. **Jamais de submit autonome** — toujours screenshot + `pre_submit_gate.py` +
   « GO » humain explicite.
3. **Jamais mentionner « ce scraper d'alternance »** dans une LDM ou un message
   à un recruteur.
4. **Avant tout commit**, vérifie `git status` : ni `.env`, ni `profil.md`, ni
   CV/LDM, ni `spotter/auth/`, ni `logs/` ne doivent être stagés.
