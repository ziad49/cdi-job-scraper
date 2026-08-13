# CLAUDE.md — Onboarding pour l'agent IA

> Ce fichier s'adresse à **toi, l'agent IA (Claude / Codex / autre)** qui démarre une
> nouvelle session sur ce projet. Il est conçu pour qu'en le lisant tu comprennes
> immédiatement (1) ce qu'est ce projet, (2) ce que l'utilisateur attend de toi,
> et (3) comment l'aider à démarrer si c'est un nouvel utilisateur.

---

## ⚠ ÉTAPE 0 — Si l'utilisateur n'a pas encore configuré son environnement

**Avant TOUTE action de scraping, candidature ou test**, vérifie que ces deux
fichiers existent à la racine du repo :

```bash
ls .env profil.md 2>/dev/null
```

- `.env`     — secrets & identité (copie de `.env.example`)
- `profil.md` — profil candidat utilisé par la LDM (copie de `profil.example.md`)

**S'ils n'existent pas (ou sont vides), arrête-toi et ouvre `DEMARRAGE.md`.**
C'est le **script d'onboarding pas-à-pas** : tu y interviewes l'utilisateur
(identité → credentials API → base Notion → fichiers CV → paramètres de
recherche → sessions ATS pré-loggées → test). Déroule ses phases dans l'ordre
avant de scraper ou candidater.

```bash
cp .env.example .env
cp profil.example.md profil.md
# puis suis DEMARRAGE.md, phase par phase
```

Aucune info personnelle n'est codée en dur dans le repo. Toute personnalisation
passe par `.env` et `profil.md`. **N'écris jamais d'infos perso (nom, email,
chemin) directement dans le code ou dans la doc** — utilise `config.CANDIDATE_*`
ou demande à l'utilisateur de mettre la valeur dans son `.env`.

---

## Ce que fait le projet

Pipeline de **scraping + scoring + candidature semi-automatique** pour les
offres d'alternance / stage en France. Trois grandes phases :

```
┌─────────────────┐   ┌──────────────────┐   ┌─────────────────────┐
│  1. SCRAPE      │ → │  2. STORE/SCORE  │ → │  3. APPLY (manuel-  │
│  multi-sources  │   │  Notion + Gemini │   │  assisté par agent) │
└─────────────────┘   └──────────────────┘   └─────────────────────┘
```

### 1. Scrape — `python main.py`

Module orchestrateur : `main.py`. Lance en parallèle les sources CDI fiables,
filtre strictement les contrats CDI et la zone configurée, déduplique, score via
Gemini, garde les offres au-dessus de `SCORE_THRESHOLD` (défaut 55), insère
dans Notion et affiche un diagnostic détaillé par source.

| Source | Méthode | Module |
|--------|---------|--------|
| France Travail | OAuth2 REST API | `scrapers/france_travail.py` |
| WTTJ | JSON API (Algolia) + HTML fallback | `scrapers/wttj.py` |
| La Bonne Alternance | apprentissage uniquement, désactivée en mode CDI | `scrapers/labonnealternance.py` |
| HelloWork | HTML scraping | `scrapers/hellowork.py` |
| Apec | JSON API | `scrapers/apec.py` |
| Indeed | HTML + Playwright | `scrapers/indeed.py`, `scrapers/indeed_playwright.py` |
| RegionsJob / JobTeaser / LesJeudis / WeLoveDevs | HTML / API | `scrapers/{regionsjob,jobteaser,lesjeudis,welovedevs}.py` |
| Sites carrière directs | crawler générique | `scrapers/direct_companies/` |

Filtres post-scrape : `services/company_size_filter.py` (taille d'entreprise),
`services/geo_filter.py` (régions ciblées), `utils/deduplicator.py` (dédup).

Flags utiles :
```bash
python main.py                  # production complète
python main.py --dry-run        # scrape + filtres locaux, aucun scoring/Notion/insert
python main.py --dry-run-scorer # simulation complète, aucun insert
python main.py --source wttj    # un seul scraper
```

Sources CDI actives : France Travail, WTTJ, HelloWork et Apec. Les autres
scrapers restent listés dans le diagnostic avec leur raison de désactivation.
Le résumé ventile par source les non-CDI, doublons, hors-zone, pré-filtres,
scoring, doublons Notion/local, insertions et erreurs HTTP/API.

### 2. Store + score

- `services/notion_client.py` — CRUD Notion via REST API directe (pas de SDK).
  Title = `Entreprise`, URL = `Link`, Status = `Statut`.
- `services/gemini_scorer.py` — scoring batch par 5 via Gemini Flash. Le prompt
  inclut le profil candidat (lu depuis `profil.md`).
- `services/offer_cache.py` — cache SQLite 24h pour les descriptions complètes
  d'offres, réduit les appels Notion de ~70%.
- `dashboard.html` + `serve_dashboard.py` — dashboard local pour visualiser et
  trier les offres scrapées.

### 3. Apply — commande "postule"

Quand l'utilisateur dit **"postule"** (ou variantes : "postule aux alternances",
"lance les candidatures"), tu dois exécuter le pipeline suivant. Détail complet
dans `AGENTS.md` ; voici la version condensée :

Le mode par défaut est un batch entièrement automatique sur toutes les offres
présentes à `À postuler` au démarrage : aucune validation utilisateur entre les
offres, mais screenshot et safety gate restent obligatoires avant chaque submit.

1. **Réserver une offre** via `python pipeline.py claim --agent <claude|codex>`.
   Crée un lock atomique dans `.apply-locks/` pour éviter les collisions multi-agent.
2. **Détecter l'ATS** depuis l'URL (WTTJ / HelloWork / Workday / SuccessFactors /
   Teamtailor / SmartRecruiters / Talentsoft). Teamtailor est officiellement supporté
   par Codex : ouvrir l'URL externe avec `tab-new` dans la session CDP visible
   `<agent>-wttj`, utiliser les commandes natives sur les refs observées et ne pas
   inventer de sélecteurs. Les autres ATS non documentés restent inconnus et sont
   confiés à Claude.
3. **Vérifier que l'offre est encore disponible** (navigation Playwright).
   Si "Plus dispo" → `python pipeline.py status <id> "Plus dispo"` et offre suivante.
4. **Réutiliser la LDM valide existante**, ou la générer seulement si elle est
   absente/invalide :
   ```bash
   python helpers.py ldm "<Entreprise>" "<Poste>" --ville "<Ville>" \
     --page-id <id> --agent <claude|codex> --copy
   ```
   → Lit `profil.md`, génère via Gemini, exporte en PDF + texte, copie dans
   `.playwright-cli-<agent>/` pour upload.
5. **Remplir le formulaire** via `playwright-cli` (jamais MCP Playwright).
   Remplir TOUS les champs, même optionnels. Pour chaque champ texte, utiliser
   `python helpers.py fill-text ...` : la valeur est passée sans pipe shell,
   puis relue exactement dans le DOM et attestée pour le `page_id`.
6. **Contrôle UTF-8 + Screenshot + Safety Gate automatique** :
   ```bash
   python helpers.py utf8-audit --agent <agent>
   python helpers.py utf8-finalize --agent <agent> --page-id <id>
   playwright-cli -s=<agent>-wttj screenshot
   python helpers.py state-write --agent <agent> --step screenshot_taken \
     --page-id <id> --submit-ready
   python scripts/pre_submit_gate.py   # DOIT exit 0 avant tout clic submit
   ```
7. **Submit automatique** uniquement si `pre_submit_gate.py` sort avec le code 0.
   Sinon, enregistrer l'échec, conserver `À postuler` et continuer le batch.
8. **Marquer "En attente"** dans Notion : `python pipeline.py status <id> "En attente"`.

Architecture multi-agent : Codex et Claude tournent en parallèle, chacun avec
son propre Chrome DebugProfile, ses sessions `<agent>-wttj/hellowork/workday/…`
et son sandbox `.playwright-cli-<agent>/`. Voir `start_browsers.sh` et
`AGENTS.md > "Mode multi-agent Codex + Claude"` pour le détail.

---

## Règles de comportement attendues

- **Source canonique des règles ops : `AGENTS.md`**. Si quelque chose dans
  CLAUDE.md contredit AGENTS.md, AGENTS.md gagne.
- **Lis `AGENTS.md`** en début de session pour les commandes exactes, les
  sessions playwright-cli, les workflows par ATS, les gotchas.
- **N'introduis JAMAIS** dans le code, la doc, ou une LDM : un nom propre, un
  email, un téléphone, un chemin `C:\Users\...` ou `/home/...`. Tout passe par
  `config.CANDIDATE_*` ou par le fichier `profil.md`.
- **Ne mentionne JAMAIS le projet "scraper d'alternance"** dans une LDM ou un
  message envoyé à un recruteur — c'est méta et perçu négativement.
- **Avant un submit** : screenshot + `submit_ready` + `pre_submit_gate.py`.
  Si le gate passe, soumettre automatiquement sans `GO`; sinon ne pas soumettre
  et continuer le batch.
- **UTF-8 obligatoire** : ne jamais piper un texte candidat depuis PowerShell
  vers Python/WSL/Bash. Utiliser `fill-text`, finaliser le rapport UTF-8 et
  bloquer toute différence source/DOM (`?`, `Ã©`, `├®`, etc.).
- Toute question salariale reçoit `43000 € brut annuel`, ou `43000 EUR` si le
  champ annuel ne précise pas brut/net. Ne jamais inventer un autre montant.
- Utiliser exclusivement les informations réelles de `profil.md`, de `config`
  et du CV; ne jamais inventer d'expérience, diplôme, technologie ou séniorité.
- **Avant un commit Git** : vérifier que `.env`, `profil.md`, `infos/CV*.pdf`,
  `candidatures/`, `logs/`, `spotter/auth/`, `spotter/profiles/` ne sont pas
  staged. Le `.gitignore` les couvre déjà mais une vérif `git status` ne coûte rien.

---

## Vérification rapide

```bash
pytest                    # tous les tests doivent passer
python main.py --dry-run  # scrape + filtres locaux sans toucher scoring/Notion
```

---

## Liens utiles

- `README.md` — setup 5 minutes pour un nouvel utilisateur
- `AGENTS.md` — règles ops détaillées (commandes, sessions, ATS, gotchas)
- `.env.example` — toutes les variables de config disponibles
- `profil.example.md` — template du profil candidat
- `memory/codex-playbook.md` — résumé alias des commandes utiles
- `memory/feedback_*_ats.md` — playbooks par ATS (Workday, SuccessFactors, …)
