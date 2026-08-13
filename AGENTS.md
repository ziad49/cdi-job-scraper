# AGENTS.md
<!-- CANONICAL SOURCE OF TRUTH for all operational rules.
     CLAUDE.md and memory/codex-playbook.md are thin pointers to this file.
     Any rule change MUST be made here first, then reflected in those files. -->

## Mémoire partagée Codex <> Claude
- **Source canonique de toutes les règles : ce fichier (`AGENTS.md`).**
- `memory/codex-playbook.md` = alias/résumé (commands utiles uniquement, pas de règles)
- Le bootstrap le plus simple est `.\start_agent.ps1 codex` ou `.\start_agent.ps1 claude` : il reserve une offre, demarre le Chrome visible de l'agent, genere la LDM et copie les fichiers dans le sandbox.
- `bash start_browsers.sh codex` / `bash start_browsers.sh claude` est un raccourci pour `bash start_browsers.sh all <agent>`.
- Les agents personnalises (`codex-2`, `claude-2`, etc.) obtiennent automatiquement leurs propres sessions, sandbox et port CDP.
- UTF-8 est obligatoire de bout en bout. Les launchers chargent `scripts/enable_utf8.ps1` et `start_browsers.sh` exporte `LANG`, `LC_ALL`, `PYTHONUTF8` et `PYTHONIOENCODING`. Ne jamais transporter un texte de candidature par un pipe PowerShell vers Python/WSL/Bash : PowerShell 5.1 peut l'encoder en ASCII et convertir `é` en `?`.
- Quand l'utilisateur dit `postule`, l'agent doit lui-meme decider s'il doit d'abord lancer le bootstrap de depart: si aucune session active et aucun lock propre n'existe pour cet agent, lancer `.\start_agent.ps1 <agent>` puis continuer automatiquement sur l'offre reservee.
- Toute modification du flux, des commandes, de la mémoire ou des règles navigateur doit être appliquée dans le même patch à `AGENTS.md`, `CLAUDE.md`, `memory/codex-playbook.md` et, si nécessaire, `.claude/skills/playwright-cli/SKILL.md`.
- `Description de l'offre` est la source canonique pour la LDM; `Notes` ne sert jamais de source LDM.
- **INTERDICTION ABSOLUE dans toute LDM/motivation/message** : ne JAMAIS mentionner le projet "Job Scraper", "scraper d'alternance", "scraping d'offres" ou tout outil d'automatisation de candidatures. C'est méta/autoréférentiel et perçu négativement par les recruteurs. Le profil candidat et le prompt LDM (`services/ldm_generator.py`) sont déjà nettoyés — ne pas réintroduire ces mentions dans `profil.md` ou dans des LDM manuelles.
- Si `Description de l'offre` manque, récupérer le contenu complet depuis `Link`, l'écrire dans le corps Notion, puis générer la LDM.
- Pour les historiques Notion, `python scripts/backfill_descriptions.py --all [--dry-run] [--mark-unavailable]`.
- Les blocs texte Notion restent sous 2000 unités UTF-16; le helper coupe automatiquement avant écriture.
- Some blocked domains (for example `lindustrie-recrute.fr`) are recovered via Playwright-rendered body text; security challenges are reported as `blocked`, not `unavailable`.
- Multi-agent apply: Codex uses `APPLY_AGENT=codex`, Claude uses `APPLY_AGENT=claude`; claim one offer first with `python pipeline.py claim --agent <agent>`, use sessions `<agent>-wttj`, `<agent>-hellowork`, `<agent>-workday`, `<agent>-successfactors`, and upload files from `.playwright-cli-<agent>/`.
- Local locks live in `.apply-locks/`; terminal statuses release them automatically, or use `python pipeline.py release <page_id> --agent <agent> --force` after an interrupted run.
- Backfill skips locked pages, so it can run in parallel with active application agents without touching claimed offers.
- Pour vérifier les changements, utiliser `pytest` depuis la racine du projet.

## Commande principale : "postule"

Quand l'utilisateur dit "postule", "postule aux alternances" ou "lance les candidatures" (ou variante), exécuter ce pipeline.
Le workflow de candidature fonctionne en **mode batch entièrement automatique** : traiter successivement toutes les offres présentes au statut `À postuler` au démarrage du batch, sans validation utilisateur intermédiaire. Les commandes navigateur, uploads, remplissages, screenshots et submits autorisés par le safety gate s'enchaînent automatiquement.
Sources de vérité du flux : `pipeline.py`, `helpers.py`, `services/notion_client.py`, `services/ldm_generator.py`, `start_browsers.sh`, `memory/codex-playbook.md`.
Règle de données d'offre : la source canonique pour la LDM est le corps de page Notion sous `Description de l'offre`. `Notes` sert aux commentaires / scoring, jamais à générer la LDM.
Pour vérifier les changements, utiliser `pytest` depuis la racine du projet.

## Profil candidat

Pour les infos personnelles et le contenu de candidature, lire en priorité `profil.md` (gitignoré — copié depuis `profil.example.md` au setup).
L'identité (nom, email, téléphone, ville, paths CV/plaquette/lettres) est exposée via `config.CANDIDATE_*` à partir de `.env` — voir `.env.example`.
Aucune info perso ne doit être codée en dur dans le repo. Si tu as besoin du nom du candidat depuis Python, utilise `config.CANDIDATE_FULL_NAME`.

### Étape 0 — Initialiser les sessions browser (OBLIGATOIRE en début de session)
```bash
# Codex
bash start_browsers.sh all codex

# Claude Code
bash start_browsers.sh all claude
```
Ce script : ferme les sessions existantes de l'agent, lance son Chrome DebugProfile visible separe, attache WTTJ (onglet 1) et HelloWork (onglet 2) via CDP.
En parallele, Codex utilise le port 9224 et les sessions `codex-wttj` / `codex-hellowork` / `codex-workday` / `codex-successfactors`; Claude utilise le port 9225 et les sessions `claude-*`.
**JAMAIS `playwright-cli -s=<agent>-wttj open <url>` ni `playwright-cli -s=<agent>-hellowork open <url>` — toujours `run-code page.goto()` pour naviguer.**

### Étape 1 — Réserver une offre "À postuler" (LIFO)
```bash
# Codex
python pipeline.py claim --agent codex

# Claude Code
python pipeline.py claim --agent claude
```
`claim` cree un lock local atomique dans `.apply-locks/` et renvoie l'offre a traiter, le sandbox et les sessions playwright-cli a utiliser. Ne jamais postuler sans claim en mode multi-agent.

### Étape 2 — Pour chaque offre (LIFO, plus récente d'abord) :

1. **Détecter l'ATS depuis l'URL** — AVANT d'ouvrir le browser :
   - `welcometothejungle.com` → WTTJ (le bouton Postuler peut rediriger vers un ATS externe)
   - `*.wd3.myworkdayjobs.com` ou `source=WORKDAY` → Workday
   - `*.successfactors.eu` → SuccessFactors
   - `*.hellowork.com` → HelloWork
   - `*.teamtailor.com` → Teamtailor — ATS officiellement supporté par Codex; ouvrir le formulaire externe avec `tab-new` dans la session CDP visible `<agent>-wttj`
   - `*.smartrecruiters.com` → SmartRecruiters — remplir automatiquement tout ce qui est possible; si le captcha exige réellement une intervention humaine, enregistrer l'échec, conserver l'offre à `À postuler` et continuer le batch.
   - `*.talentsoft.com` ou `aplitrak.com` → Talentsoft (voir ATS Knowledge) — compte par domaine, créer si inconnu

2. **Ouvrir le navigateur et vérifier la disponibilité** — naviguer vers l'URL de l'offre :
```bash
playwright-cli -s=<agent>-wttj run-code "async page => { await page.goto('<url>', {waitUntil:'domcontentloaded'}) }"
```
   - Si le snapshot contient `"Cette offre n'est plus disponible."` → `python pipeline.py status <page_id> "Plus dispo"`, passer à la suivante. **NE PAS générer de LDM.**
   - Si le lien "Postuler" contient `smartrecruiters` → naviguer et remplir normalement. Si le captcha bloque réellement le submit, ne pas attendre l'utilisateur : enregistrer le blocage, ajouter le page_id aux exclusions du batch, libérer le lock et passer à l'offre suivante.
   - Si le lien "Postuler" contient `talentsoft` ou `aplitrak` → traiter comme Talentsoft.
   - Si le lien "Postuler" contient `teamtailor` → traiter comme Teamtailor, sans handoff vers Claude : extraire l'URL et l'ouvrir avec `playwright-cli -s=<agent>-wttj tab-new "<url>"`.
   - Si l'offre est disponible → noter l'URL du vrai ATS (workday, successfactors, etc.) et continuer.

3. **Préparer la LDM** — UNIQUEMENT si l'offre est confirmée disponible (sauf Workday qui ne supporte que le CV). Réutiliser la LDM déjà préparée pour cette offre lorsqu'elle existe et est valide; ne la régénérer que si elle est absente, vide, illisible ou ne correspond pas à l'offre :
```bash
python helpers.py ldm "<Entreprise>" "<Poste>" --ville "<Ville>" --page-id <page_id> --agent <agent> --copy
```
Cette commande génère la LDM et copie CV + LDM + Plaquette dans `.playwright-cli-<agent>/`. Si l'offre est expirée selon Notion (SKIP_PLUS_DISPO), passer à la suivante.

Pour les anciennes offres sans corps de description, le rattrapage se fait avec:
```bash
python scripts/backfill_descriptions.py --status "À postuler" --domain welcometothejungle.com --dry-run
```
Le backfill est idempotent: il relit les offres ciblées, skip celles qui ont déjà `Description de l'offre`, tente de récupérer la description complète depuis `Link`, l'écrit dans Notion, et peut marquer `Plus dispo` si l'offre est morte avec `--mark-unavailable`.
Attention Notion: le chunking des descriptions respecte la limite de 2000 unités UTF-16 par bloc texte (pas 2000 caractères Python). Le helper coupe automatiquement avant écriture.
Pour tout le base Notion, utiliser `python scripts/backfill_descriptions.py --all [--dry-run] [--mark-unavailable]`.

4. **Remplir le formulaire** via `playwright-cli` (voir section ci-dessous).

5. **Remplir TOUS les champs, même optionnels** — Règle absolue : ne jamais laisser un champ vide si on peut le remplir. En particulier :
   - **Motivation / Message / Lettre de motivation** : toujours remplir avec le texte de la LDM (lire `.playwright-cli-<agent>/ldm_text.txt`)
   - **Compétences, langues, expériences, formation** : remplir si le formulaire le permet
   - **Questions de présélection** : répondre systématiquement
   - Ne pas sauter un champ sous prétexte qu'il n'est pas obligatoire
   - **Prétentions salariales / salaire souhaité / expected salary / salary expectations** : répondre `43000 € brut annuel`. Si le champ demande un montant annuel sans préciser brut/net, répondre `43000 EUR`. Ne jamais utiliser un autre montant.
   - Utiliser uniquement les informations réelles de `profil.md`, `config.CANDIDATE_*` et du CV. Ne jamais inventer une expérience, un diplôme, une technologie ou un niveau de séniorité.
   - Pour chaque champ texte, utiliser le wrapper qui appelle la commande native `playwright-cli fill`, relit immédiatement la valeur dans le DOM en base64 UTF-8 et l'enregistre dans le rapport lié au `page_id` :
     ```bash
     python helpers.py fill-text --agent <agent> --session <session> --target <ref> --value "Développeur" --page-id <id> --label poste
     python helpers.py fill-text --agent <agent> --session <session> --target <ref> --value-file .playwright-cli-<agent>/ldm_text.txt --page-id <id> --label motivation
     ```
   - Ne jamais utiliser `Get-Content ... | python`, `echo "$TEXTE" | ...`, une variable PowerShell pipée, ni un script temporaire écrit sans encodage explicite pour transporter du texte candidat.

6. **Completer le profil candidat avant submit** — Ne jamais ignorer les sections de profil, meme optionnelles: experiences professionnelles, formation/education, langues, competences, liens, mobilite, disponibilite, autorisation de travail, questions de preselection et tout bloc equivalent. Les remplir ou les verifier explicitement avant le screenshot final.

6. **Contrôle UTF-8 + Screenshot + Safety Gate automatique** avant submit final :
   ```bash
   python helpers.py utf8-audit --agent <agent>
   python helpers.py utf8-finalize --agent <agent> --page-id <id>
   playwright-cli -s=<agent>-wttj screenshot
   python helpers.py state-write --agent <agent> --step screenshot_taken --page-id <id> --entreprise "X" --submit-ready
   python scripts/pre_submit_gate.py   # MUST exit 0 before any submit click
   ```
   - `utf8-finalize` exige au moins un champ texte relu et identique. Toute corruption `é → ?`, `é → Ã©`, `é → ├®`, tout texte source déjà corrompu ou tout rapport absent/bâclé bloque `submit_ready` et le Safety Gate.
   - Le contrôle UTF-8 n'est jamais contourné par `pre_submit_gate.py --force`.
   - Si le gate sort avec le code 0, cliquer automatiquement sur le submit final sans attendre de `GO` utilisateur.
   - Si le gate échoue, ne pas soumettre : enregistrer l'échec, ajouter le page_id aux exclusions du batch, libérer le lock en conservant l'offre à `À postuler`, puis continuer.

7. **Post-submit** — Mettre à jour Notion :
```bash
python pipeline.py status <page_id> "En attente" --agent codex
# ou:
python pipeline.py status <page_id> "En attente" --agent claude
```

8. Passer à l'offre suivante.

### Mode batch automatique
- Capturer au démarrage l'ensemble des offres actuellement `À postuler`, puis les traiter une par une jusqu'à épuisement de cet ensemble.
- Ne demander aucune validation intermédiaire à l'utilisateur. Les éventuelles autorisations imposées par l'environnement d'exécution ne modifient pas la logique applicative.
- Après succès : statut `En attente`, libération du lock, offre suivante.
- Offre expirée/indisponible : statut `Plus dispo`, libération du lock, offre suivante.
- Captcha, intervention humaine indispensable, ATS inconnu ou safety gate en échec : enregistrer la raison, conserver `À postuler`, exclure le page_id du reste du batch courant, libérer le lock, offre suivante.
- Un échec sur une offre ne doit jamais bloquer tout le batch.

### Marquer une offre expirée / indisponible
```bash
python pipeline.py status <page_id> "Plus dispo" --agent codex
# ou:
python pipeline.py status <page_id> "Plus dispo" --agent claude
```

### SmartRecruiters — captcha manuel
SmartRecruiters a un captcha slider. Protocole :
1. Naviguer vers l'URL d'application SmartRecruiters dans le Chrome visible.
2. Remplir le formulaire (nom, email, CV, LDM) sauf le captcha.
3. Si le captcha est déjà résolu ou n'empêche pas la validation, appliquer le safety gate et soumettre automatiquement.
4. Si une intervention humaine est indispensable, enregistrer `captcha_required`, conserver l'offre à `À postuler`, l'exclure du batch courant, libérer son lock et continuer sans attendre.

### HelloWork "Postuler sur le site du partenaire" — règle de décision rapide
Quand le snapshot HelloWork montre "Postuler sur le site du partenaire" :
1. Cliquer le bouton → lire l'output immédiatement
2. Si la page navigue vers une URL externe → traiter comme ATS externe (détecter, ouvrir dans bonne session)
3. Si le turbo-frame `#offer-detail-step-frame` reste en loader après 3s → **SKIP immédiat**, laisser "À postuler", passer à la suivante. Ne pas insister.
**Maximum 2 tentatives** sur ce pattern. Au 2ème échec → SKIP sans exception.

## playwright-cli — Règles d'utilisation

**NEVER use MCP Playwright tools (`mcp__playwright__*`).** Toujours `playwright-cli` via Bash.

Config `.playwright/cli.config.json` charge automatiquement `headed: true, persistent: true`.

### Mode multi-agent Codex + Claude
En parallele, les exemples avec `-s=wttj`, `-s=hellowork`, `-s=workday`, `-s=successfactors` doivent etre lus avec le prefixe agent: Codex utilise `codex-wttj` etc.; Claude utilise `claude-wttj` etc. Les fichiers a uploader viennent de `.playwright-cli-codex/` ou `.playwright-cli-claude/`. Ne jamais utiliser les sessions non prefixees quand les deux agents postulent en meme temps.

### Token efficiency (CRITIQUE)
1. **Chaque commande renvoie un snapshot** — ne JAMAIS appeler `snapshot` séparément après `click`/`fill`/`open`/`run-code`. Lire le output directement.
2. **Commandes natives en priorité absolue** : `click`, `select`, `check`, `upload` avec refs du snapshot. Pour un champ texte, utiliser `python helpers.py fill-text ...` qui orchestre la commande native `playwright-cli fill` puis `eval` pour une comparaison exacte. `run-code` = DERNIER RECOURS uniquement.
3. **`run-code` interdit pour l'investigation** — si on ne sait pas quoi faire, lire le snapshot existant, pas lancer un run-code pour explorer. Maximum 1 run-code d'investigation par offre.
4. **Pas de screenshot** pendant le remplissage — seulement avant le submit final
5. **Ne PAS grep/filter le snapshot** — lire le output brut de la commande, il contient déjà le snapshot complet
6. **Décision rapide sur les patterns inconnus** — max 2 essais sur un pattern bloquant, puis SKIP et offre suivante.

### Gestion des onglets — IMPORTANT
**Chaque agent utilise son propre Chrome DebugProfile visible via CDP + `tab-new`.** Jamais de browser séparé invisible. Codex garde ses onglets `codex-*`, Claude les siens `claude-*`.

Si une URL ATS externe est détectée dans le snapshot (Workday, SuccessFactors, Teamtailor…) :
1. **Extraire l'URL** depuis le snapshot (attribut `/url:` du lien)
2. **Ouvrir un nouvel onglet** dans le Chrome visible avec la session de la table ATS : par exemple `playwright-cli -s=<agent>-workday tab-new "<url>"`, ou `playwright-cli -s=<agent>-wttj tab-new "<url>"` pour Teamtailor
3. **Remplir le formulaire** avec cette même session et les commandes natives playwright-cli
4. **Fermer l'onglet** quand terminé avec `tab-close` dans cette même session

NE JAMAIS cliquer sur un lien qui ouvre un nouvel onglet. Toujours extraire l'URL et utiliser `tab-new`.
**JAMAIS `playwright-cli -s=<agent>-workday open <url>` ni `playwright-cli -s=<agent>-successfactors open <url>`** — ouvre un browser séparé invisible.

### Ordre des opérations
**Sessions CDP (wttj, hellowork) — déjà attachées par start_browsers.sh pour l'agent courant :**
1. `run-code "async page => { await page.goto('<url>', {waitUntil:'domcontentloaded'}) }"` — naviguer
2. `state-load <file>` — si besoin de recharger les cookies
3. Recharger si nécessaire : `run-code "async page => { await page.reload(); }"`

**Sessions ATS externes (workday, successfactors, teamtailor) — via tab-new dans le Chrome visible :**
1. `tab-new <url>` — ouvre onglet 3+ dans le Chrome DebugProfile (snapshot dans l'output)
2. Remplir formulaire normalement
3. `tab-close` — ferme l'onglet ATS quand terminé

### Sessions par ATS
| ATS | Session | Mode | Auth |
|-----|---------|------|------|
| WTTJ natif | `-s=<agent>-wttj` | **Chrome CDP** (onglet 1) | déjà chargé par start_browsers.sh |
| HelloWork | `-s=<agent>-hellowork` | **Chrome CDP** (onglet 2) | déjà chargé par start_browsers.sh |
| Workday | `-s=<agent>-workday` | **Chrome CDP** (tab-new) | `tab-new <url>` → `tab-close` quand fini |
| SuccessFactors | `-s=<agent>-successfactors` | **Chrome CDP** (tab-new) | `tab-new <url>` → `tab-close` quand fini |
| Teamtailor | `-s=<agent>-wttj` | **Chrome CDP** (tab-new) | ATS supporté par Codex; commandes natives sur les refs observées, puis screenshot + gate + submit automatique si gate OK |
| Talentsoft/Cegid | `-s=<agent>-wttj` | Chrome CDP | Compte par domaine (voir `memory/feedback_talentsoft_ats.md`) |
| SmartRecruiters | `-s=<agent>-wttj` | Chrome CDP | Remplir automatiquement; si captcha humain indispensable, enregistrer et passer à la suivante |

### Chrome CDP — architecture par agent
**Chaque agent (Codex ou Claude) utilise son propre Chrome DebugProfile.** Les ATS d'un même agent partagent sa fenêtre Chrome via `tab-new`, mais les deux agents ne partagent jamais le même profil en parallèle.
FriendlyCaptcha et Cloudflare ne bloquent pas le vrai Chrome avec DebugProfile.

**Démarrage complet (préférer) :**
```bash
bash start_browsers.sh all codex   # ou: bash start_browsers.sh all claude
```

**RÈGLES ABSOLUES après attach --cdp :**
- NE JAMAIS `playwright-cli -s=<agent>-wttj open <url>` — crée un 2ème browser invisible
- NE JAMAIS `playwright-cli -s=<agent>-hellowork open <url>` — idem
- NE JAMAIS `playwright-cli -s=<agent>-workday open <url>` — idem (browser séparé invisible !)
- NE JAMAIS `playwright-cli -s=<agent>-successfactors open <url>` — idem
- NE JAMAIS utiliser `open <url>` pour Teamtailor — utiliser `playwright-cli -s=<agent>-wttj tab-new "<url>"`
- Naviguer WTTJ/HelloWork : `playwright-cli -s=<agent>-wttj run-code "async page => { await page.goto('https://...', {waitUntil:'domcontentloaded'}) }"`
- Ouvrir Workday/SF : `playwright-cli -s=<agent>-workday tab-new "<url>"` (onglet visible dans Chrome)

Après modifications importantes, sauvegarder : `bash start_browsers.sh save`

### WTTJ — Workflow spécifique
WTTJ tourne en Chrome CDP de l'agent courant (onglet 1) — naviguer via `run-code page.goto()`, jamais `open`.

WTTJ a deux cas :
- **WTTJ natif** (formulaire intégré) : le bouton "Postuler" ouvre un formulaire in-page. LDM = textarea.
- **WTTJ redirect** (ATS externe) : le lien "Postuler" a une URL vers Workday/SuccessFactors/Teamtailor/etc. → extraire l'URL, l'ouvrir via `tab-new` dans la bonne session ATS (`playwright-cli -s=<agent>-workday tab-new "<url>"` pour Workday, `playwright-cli -s=<agent>-wttj tab-new "<url>"` pour Teamtailor). Ne pas naviguer sur WTTJ, juste ouvrir l'onglet ATS.

Pour distinguer : après `run-code page.goto()`, lire le snapshot. Si le lien "Postuler" a un `/url:` contenant `workday`, `successfactors`, `teamtailor`, `smartrecruiters`, `aplitrak`, `talentsoft`, etc. → c'est un redirect.

### Teamtailor — Workflow spécifique
Teamtailor est un ATS connu et officiellement supporté par Codex. Il ne provoque pas de handoff vers Claude.
1. Depuis WTTJ, extraire l'URL `*.teamtailor.com` du lien "Postuler" et ouvrir un onglet dans le Chrome visible avec `playwright-cli -s=<agent>-wttj tab-new "<url>"`.
2. Lire le snapshot retourné, puis privilégier exclusivement les commandes natives `click`, `fill`, `select`, `check` et `upload` avec les refs observées. Ne pas inventer de sélecteur spécifique Teamtailor.
3. Remplir et vérifier toutes les sections, y compris les champs optionnels et la plaquette si un upload approprié est proposé.
4. Avant tout clic final Postuler/Submit : screenshot, état `screenshot_taken` avec `submit_ready: true`, puis `python scripts/pre_submit_gate.py`. Si le gate réussit, soumettre automatiquement; sinon enregistrer l'échec et passer à la suivante.
5. Tout ATS autre que ceux explicitement documentés reste inconnu et suit la règle générale de handoff vers Claude.

### Commandes essentielles
```bash
# Naviguer (CDP — WTTJ et HelloWork) :blo
playwright-cli -s=<agent>-wttj run-code "async page => { await page.goto('<url>', {waitUntil:'domcontentloaded'}) }"
# Ouvrir ATS externe (Workday, SuccessFactors, Teamtailor) dans le Chrome visible :
playwright-cli -s=<agent>-workday tab-new <url>              # ouvre onglet 3+ dans le Chrome DebugProfile (retourne snapshot)
playwright-cli -s=<agent>-workday tab-close                  # ferme l'onglet ATS quand terminé
playwright-cli -s=<agent>-wttj tab-new <teamtailor-url>      # Teamtailor dans le Chrome visible; puis commandes natives sur refs observées
playwright-cli -s=<agent>-wttj click e15                     # click par ref (retourne snapshot)
playwright-cli -s=<agent>-wttj click "role=button[name=X]"   # click par selector (retourne snapshot)
playwright-cli -s=<agent>-wttj fill e7 "value"               # remplir champ (retourne snapshot)
playwright-cli -s=<agent>-wttj select e9 "option"            # dropdown (retourne snapshot)
playwright-cli -s=<agent>-wttj check e12                     # checkbox (retourne snapshot)
playwright-cli -s=<agent>-wttj upload .playwright-cli-<agent>/CV.pdf # upload fichier
playwright-cli -s=<agent>-wttj screenshot                    # screenshot (SEULEMENT avant submit)
playwright-cli -s=<agent>-wttj state-load spotter/auth/X.json  # charger session (APRÈS open)
playwright-cli -s=<agent>-wttj run-code "async page => {}"   # JS arbitraire (retourne snapshot)
playwright-cli -s=<agent>-wttj tab-new <url>                 # nouvel onglet (email OTP uniquement)
playwright-cli -s=<agent>-wttj dialog-accept                 # accepter dialog
playwright-cli -s=<agent>-wttj close                         # fermer browser (CDP = détacher seulement)
```

### Plaquette alternance (obligatoire)
Chercher les champs upload optionnels ("Autres documents", "Portfolio"). Si trouvé → upload `infos/Plaquette_alternance.pdf`.

## helpers.py — Utilitaires réutilisables (économise des tokens)

```bash
# Générer LDM + copier fichiers dans sandbox (remplace les 2 étapes python + cp)
python helpers.py ldm "<Entreprise>" "<Poste>" [--ville "<Ville>"] [--page-id <page_id>] [--copy]

# Print LDM comme JSON string (pour run-code playwright fill textarea)
LDM_JSON=$(python helpers.py ldm-json)
playwright-cli -s=SESSION run-code "async page => { const ta = await page.locator('SELECTOR').locator('textarea').first(); await ta.fill($LDM_JSON); return 'filled'; }"

# Récupérer dernier OTP depuis Gmail IMAP (donner mots-clés du From:)
python helpers.py otp successfactors bouygues
python helpers.py otp capgemini

# Récupérer URL complète d'une offre Notion
python helpers.py url <page_id>

# Mettre à jour statut Notion (remplace pipeline.py status)
python helpers.py status <page_id> "En attente"
python helpers.py status <page_id> "Plus dispo"

# Copier CV/LDM/Plaquette dans .playwright-cli/
python helpers.py copy "<Entreprise>"

# Remplissage texte UTF-8 vérifié (valeur courte ou fichier long)
python helpers.py fill-text --agent codex --session codex-wttj --target e7 --value "Île-de-France" --page-id <id> --label localisation
python helpers.py fill-text --agent codex --session codex-wttj --target e8 --value-file .playwright-cli-codex/ldm_text.txt --page-id <id> --label motivation
python helpers.py utf8-audit --agent codex
python helpers.py utf8-finalize --agent codex --page-id <id>
```

**Workflow LDM complet en 2 commandes :**
```bash
python helpers.py ldm "Thales" "Ingenieur IA" --ville "Paris" --page-id <page_id> --copy
LDM_JSON=$(python helpers.py ldm-json)
# → puis fill textarea avec $LDM_JSON dans run-code
```

## Scraping Pipeline

```bash
python main.py                          # production complète
python main.py --dry-run                # scrape + filtres locaux, sans scoring/Notion/écriture
python main.py --dry-run-scorer         # simulation complète avec scoring + dédup Notion, sans écriture
python main.py --source wttj            # un seul scraper
```

| Source | Méthode | Module |
|--------|---------|--------|
| France Travail | OAuth2 REST API | `scrapers/france_travail.py` |
| WTTJ | JSON API + HTML fallback | `scrapers/wttj.py` |
| La Bonne Alternance | API d'apprentissage, diagnostic uniquement en mode CDI | `scrapers/labonnealternance.py` |
| HelloWork | HTML scraping | `scrapers/hellowork.py` |
| Apec | JSON API | `scrapers/apec.py` |

Le pipeline de recherche courant cible uniquement les CDI en développement logiciel.
Les sources actives sont France Travail, WTTJ, HelloWork et Apec. France Travail
requiert ses identifiants OAuth; une absence ou erreur d'authentification doit être
rapportée comme erreur de source, jamais comme succès à zéro offre. La Bonne
Alternance est affichée dans le diagnostic mais désactivée car elle ne distribue que
des opportunités d'apprentissage. Indeed, RegionsJob, LesJeudis, WeLoveDevs et
JobTeaser restent visibles avec leur raison de désactivation tant que leur contrat ou
leur endpoint ne peut pas être vérifié de façon fiable.

Chaque fin de run affiche, par source : brut, non-CDI, doublons, hors-zone,
pré-filtres détaillés, envoyé au scoring, rejeté par score, déjà dans Notion/local,
prêt à ajouter, ajouté et erreurs HTTP/API. `SEARCH_PAGES_PER_QUERY`,
`SEARCH_RESULTS_PER_PAGE`, `MAX_OFFERS_PER_SOURCE` et `SEARCH_DEPARTMENTS`
pilotent la couverture; le plafond s'applique après un parcours équilibré des requêtes.

## Architecture

**Pipeline** : Scrape → CDI → Dedup → Geo → Score (Gemini) → Check Notion → Insert → Email

**Modules clés :**
- `services/notion_client.py` — CRUD Notion (REST API directe)
- `services/ldm_generator.py` — LDM personnalisée via Gemini Flash sur Vertex AI via Google Gen AI SDK, 1 page PDF max
- `services/gemini_scorer.py` — Scoring batch par 5, seuil >= 55
- `services/gmail_reader.py` — IMAP pour OTP automatique

**Notion DB :** ID dans `.env` (`NOTION_DATABASE_ID`). Title = `Entreprise`, URL = `Link`, Status = `Statut`.

**Fichiers candidat (configurés via `.env`) :**
- CV : `CANDIDATE_CV_PATH`
- Plaquette : `CANDIDATE_PLAQUETTE_PATH` (défaut : `infos/Plaquette_alternance.pdf`)
- LDM : générée dans `CANDIDATE_LETTRES_DIR/{Entreprise}/LDM_<slug>.pdf`

## GCP Deployment

```powershell
.\deploy_full.ps1                    # deploy complet
gcloud functions logs read job-scraper-alternance --gen2 --region=europe-west1 --limit=50
```

## Gotchas

- Scripts `.ps1` restent 100% ASCII pour compatibilité PS5.1, mais ils doivent charger `scripts/enable_utf8.ps1`; cela fixe les code pages, `$OutputEncoding`, Python et les variables transmises via `WSLENV` sans supprimer les accents des données.
- `pwsh` (PowerShell 7) non installé — utiliser `powershell.exe -ExecutionPolicy Bypass -File script.ps1`
- `.claude/skills/` est une NTFS junction → `.agents/skills/` — ne jamais éditer via `.claude/skills/`
- `config.py` charge les env vars à l'import → `load_dotenv()` AVANT tout import config
- Notion URL property = `Link` (pas `URL`)
- Les PDF LDM utilisent obligatoirement une police TTF Unicode (Arial/Segoe UI/DejaVu/Liberation). Aucun repli Latin-1/ASCII n'est autorisé; si aucune police Unicode n'est disponible, la génération échoue sans remplacer de caractère.
- WTTJ retourne HTTP 200 même pour les offres expirées — vérifier le titre de la page pour "Erreur 404"
- WTTJ batch check : utiliser `run-code` avec `page.goto()` en boucle pour vérifier les titres rapidement
- HelloWork "Postuler sur le site du recruteur" : le turbo-frame reste en loader si pas logged in → login requis
- SuccessFactors : `#privacy-overlay` bloque les clics → `document.getElementById('privacy-overlay')?.remove()`
- SuccessFactors upload : cliquer `.glyphicon-plus` → "Charger depuis l'appareil" → `setInputFiles()` sur le `input[type=file]`
- SuccessFactors privacy : appeler `page.evaluate(() => openDpcsDialog(true))` puis cliquer "Oui"
- CSS selectors avec `:` dans l'ID : utiliser `[id="44:_attach"]` au lieu de `#44:_attach`
- Offres expirées : marquer "Plus dispo" (PAS "Refus")
- ATS knowledge détaillé : voir `memory/feedback_*_ats.md`

## Session Handoff — ACTIVE-CONTEXT (.apply-state/)

Each agent writes `.apply-state/<agent>.json` so the other can resume after a crash or handoff.

```jsonc
{
  "schema": 1,
  "agent": "claude",           // or "codex"
  "page_id": "abc-123",
  "entreprise": "Thales",
  "poste": "Ingénieur IA",
  "url": "https://...",
  "ats_type": "workday",       // wttj | hellowork | workday | successfactors | teamtailor | talentsoft | other
  "step": "screenshot_taken",  // see ordered enum below
  "submit_ready": false,       // true après screenshot automatique, rend l'offre éligible au pre_submit_gate
  "timestamp": "2026-05-09T14:00:00Z"
}
```

**Step enum (ordered):** `claimed` → `navigated` → `availability_checked` → `ldm_generated` → `ats_opened` → `form_filling` → `profile_complete` → `screenshot_taken` → `submitted`

**Rules:**
- Written at `claimed` by the agent that ran `pipeline.py claim`
- Updated manually after each major step via:
  ```bash
  python helpers.py state-write --agent claude --step screenshot_taken --page-id <id> --entreprise "Thales" --submit-ready
  python helpers.py state-read --agent claude   # Codex reads this to resume
  ```
- `submit_ready: true` + `step: screenshot_taken` = exécuter `pre_submit_gate.py`; submit automatique uniquement si le gate sort 0
- If agent restarts mid-offer: read state file, resume from `step` — skip already-completed steps
- Codex handoff to Claude: Codex sets `submit_ready: false`, Claude reads state and takes over from `step`

## Division of Labor — Claude vs Codex

| Task | Optimal agent | Reason |
|------|---------------|--------|
| LDM generation | **Claude** | Long-form French coherence, Gemini API judgment |
| Unknown ATS / edge cases | **Claude** | Better improvisation on new patterns; Teamtailor est explicitement exclu de cette catégorie |
| Form filling (known ATS: WTTJ/HW/Workday/Teamtailor) | **Codex** | Lower latency, deterministic on known patterns |
| `claim` / `status` / file copy / OTP | Either | Pure CLI, no judgment needed |
| ATS knowledge encoding (new `feedback_*.md`) | **Claude** | Writes, Codex reads |
| Backfill / scraping pipeline | Either | Gemini Flash handles scoring |

**Key rule:** Claude writes ATS playbooks in `memory/feedback_*_ats.md`. Codex reads and executes them. Never have Codex improvise on an unknown ATS — hand off to Claude.

## Browser Garbage Collector

Orphaned `chrome.exe` processes (from bad `playwright-cli open` calls or crashed sessions) cause Windows port exhaustion and memory pressure. Kill them before each session:

```powershell
.\gc_browsers.ps1                  # kill all agent DebugProfile Chromes + stale locks
.\gc_browsers.ps1 -Agent codex     # only codex
.\gc_browsers.ps1 -DryRun          # preview without killing
```

`start_agent.ps1` calls this automatically at startup. Run manually after a crash.

**Windows Defender:** Add the DebugProfile paths to Defender exclusions to avoid per-launch behavioral scans (remplace `$env:LOCALAPPDATA` par ton path si nécessaire) :
```powershell
$base = Join-Path $env:LOCALAPPDATA "Google\Chrome\DebugProfile"
Add-MpPreference -ExclusionPath $base
Add-MpPreference -ExclusionPath "$base-codex"
Add-MpPreference -ExclusionPath "$base-claude"
```

## Skills Junction (one-time setup)

`.agents/skills/` = canonical skill source (committed to Git, read by Codex).
`.claude/skills/` = NTFS junction → `.agents/skills/` (not committed, used by Claude Code).

```powershell
.\setup_agent_env.ps1   # creates junction, updates .gitignore, runs GC
```

Edit skills only in `.agents/skills/` — changes are instantly visible to both agents via the junction.
