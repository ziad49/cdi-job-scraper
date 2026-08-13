# Codex Playbook - Scraping_Alternances

## ⚠ Source canonique : AGENTS.md
**Toutes les règles opérationnelles sont dans `AGENTS.md`.** Ce fichier ne contient que les commandes rapides. Lire AGENTS.md en cas de doute.

## Sources de vérité
- **`AGENTS.md`** : toutes les règles et le flux "postule" — **lire en premier**
- `.agents/skills/playwright-cli/SKILL.md` : usage navigateur Codex pour ce repo
- `CLAUDE.md` : pointer → AGENTS.md (plus d'archive historique)
- `pipeline.py` : commandes Notion + LDM + statut
- `helpers.py` : LDM JSON, OTP Gmail, URL Notion, copie sandbox
- `start_browsers.sh` : bootstrap Chrome CDP visible
- `services/notion_client.py` : client Notion réel du projet
- `services/offer_description.py` : recuperation/cache des descriptions completes d'offres
- Le template Notion `Créer un(e) item` contient déjà `Description de l'offre`
- `Notes` n'est jamais la source de vérité pour la LDM
- **INTERDIT dans toute LDM/motivation/message** : mentionner le projet "Job Scraper", "scraper d'alternance" ou tout outil d'automatisation de candidatures (méta, perçu négativement). `services/ldm_generator.py` interdit explicitement et `profil.md` ne le liste plus.
- Notion limite chaque bloc texte à 2000 unités UTF-16; le helper de description coupe automatiquement avant écriture
- Pour tout le Notion, `python scripts/backfill_descriptions.py --all [--dry-run] [--mark-unavailable]`

## Commandes utiles
```bash
bash start_browsers.sh all codex
bash start_browsers.sh all claude
python pipeline.py claim --agent codex
python pipeline.py claim --agent claude
python pipeline.py list --limit 10
python pipeline.py desc <page_id>
python pipeline.py ldm "<entreprise>" "<poste>" --ville "<ville>" --page-id <page_id>
python pipeline.py status <page_id> "En attente" --agent codex
python pipeline.py status <page_id> "En attente" --agent claude
python pipeline.py locks
python pipeline.py release <page_id> --agent codex --force
python scripts/backfill_descriptions.py --status "À postuler" --domain welcometothejungle.com --dry-run
python scripts/backfill_descriptions.py --status "À postuler" --mark-unavailable

python helpers.py ldm "<Entreprise>" "<Poste>" --ville "<Ville>" --page-id <page_id> --agent codex --copy
python helpers.py ldm-json --agent codex
python helpers.py otp <from_pattern>
python helpers.py url <page_id>
python helpers.py status <page_id> "Plus dispo" --agent codex
python helpers.py copy "<Entreprise>" --agent codex
python helpers.py fill-text --agent codex --session codex-wttj --target <ref> --value "Développeur" --page-id <id> --label poste
python helpers.py fill-text --agent codex --session codex-wttj --target <ref> --value-file .playwright-cli-codex/ldm_text.txt --page-id <id> --label motivation
python helpers.py utf8-audit --agent codex
python helpers.py utf8-finalize --agent codex --page-id <id>
pytest
python main.py --dry-run
python main.py --dry-run-scorer

# Session handoff state
python helpers.py state-write --agent codex --step screenshot_taken --page-id <id> --entreprise "X" --submit-ready
python helpers.py state-read --agent codex

# Browser GC + env setup
.\gc_browsers.ps1 -Agent codex
.\setup_agent_env.ps1
```

## Raccourci logique du flux
1. Notion -> offres `Statut = "À postuler"`
2. `python pipeline.py claim --agent <codex|claude>` reserve une offre avec un lock local `.apply-locks/`
3. **AVANT tout** : naviguer vers l'URL de l'offre et vérifier la disponibilité
   - `"Cette offre n'est plus disponible."` → `status "Plus dispo"` immédiatement, offre suivante. **NE PAS générer de LDM.**
   - Lien Postuler → `smartrecruiters` → remplir automatiquement; si le captcha exige une intervention humaine, enregistrer `captcha_required`, conserver `À postuler`, libérer le lock et continuer le batch.
   - Lien Postuler → `talentsoft`/`aplitrak` → traiter comme Talentsoft.
   - Lien Postuler → `teamtailor` → ATS supporté par Codex : extraire l'URL et utiliser `playwright-cli -s=<agent>-wttj tab-new "<url>"`; aucun handoff Claude.
4. **SEULEMENT SI l'offre est disponible** : réutiliser la LDM valide existante; générer + copier seulement si elle est absente ou invalide
   `python helpers.py ldm "<Entreprise>" "<Poste>" --ville "<Ville>" --page-id <id> --agent <agent> --copy`
5. Remplissage formulaire via `playwright-cli` sur le Chrome CDP visible de l'agent
   - **RÈGLE ABSOLUE : remplir TOUS les champs, même optionnels**
   - Motivation/Message/Lettre : toujours remplir avec le texte LDM (`.playwright-cli-<agent>/ldm_text.txt`)
   - Ne jamais laisser un champ vide si on peut le remplir
   - Salaire demandé : `43000 € brut annuel`; si annuel sans brut/net : `43000 EUR`; aucun autre montant
   - Informations réelles uniquement (`profil.md`, `config`, CV), sans expérience/diplôme/technologie/séniorité inventés
   - Chaque champ texte passe par `python helpers.py fill-text ...`; ne jamais piper un texte PowerShell vers Python/WSL/Bash
6. Avant submit, completer ou verifier toutes les sections de profil meme optionnelles: experiences, formation/education, langues, competences, liens, mobilite, disponibilite, autorisation de travail et questions de preselection
7. `utf8-audit` + `utf8-finalize`, puis screenshot + `submit_ready` + `python scripts/pre_submit_gate.py`. Toute différence source/DOM ou tout rapport absent bloque la soumission.
8. Gate 0 → submit automatique sans GO; gate non-zéro → enregistrer, conserver `À postuler`, libérer le lock et continuer
9. Succès → `python pipeline.py status <page_id> "En attente" --agent <codex|claude>`, puis offre suivante

## Backfill descriptions
Mode maintenance pour les anciennes offres déjà dans Notion mais sans corps de description.
- Filtre les pages par statut puis ignore celles qui ont déjà `Description de l'offre`
- Récupère la page publique via `Link`
- Écrit la description complète sous le corps de page Notion
- Peut marquer `Plus dispo` pour les offres mortes avec `--mark-unavailable`
- Utiliser `--dry-run` pour vérifier avant écriture

## Règles navigateur
- Codex : `bash start_browsers.sh all codex`, sessions `codex-wttj`, `codex-hellowork`, `codex-workday`, `codex-successfactors`
- Claude : `bash start_browsers.sh all claude`, sessions `claude-wttj`, `claude-hellowork`, `claude-workday`, `claude-successfactors`
- WTTJ / HelloWork : `run-code` avec `page.goto()`
- Workday / SuccessFactors : `tab-new <url>` puis `tab-close`
- Teamtailor : `playwright-cli -s=<agent>-wttj tab-new "<url>"`, puis commandes natives `click`/`fill`/`select`/`check`/`upload` sur les refs observées; ne jamais inventer de sélecteur spécifique
- Ne pas utiliser `open <url>` pour les sessions CDP partagées
- Un seul Chrome visible par agent, pas de browser séparé invisible
- Teamtailor reste soumis au screenshot final, à `submit_ready` et à `pre_submit_gate.py`, puis submit automatique si le gate passe; les autres ATS non documentés restent inconnus et sont exclus du batch courant

## Batch automatique
- Traiter toutes les offres `À postuler` présentes au démarrage, une par une, sans validation utilisateur intermédiaire.
- Succès → `En attente`; expirée → `Plus dispo`; captcha/intervention/gate/ATS inconnu → enregistrer, laisser `À postuler`, exclure du batch courant et continuer.

## Mémoire legacy
- Les dossiers `.claude/` et `ScraperAlternance/.claude/` peuvent contenir des archives utiles si présents
- Si l'utilisateur a un dossier `~/.openclaw/workspace/memory/` historique avec des notes ATS, c'est une source à consulter
- Rien n'est supprimé : on s'en sert comme contexte, puis on centralise le comportement courant ici
