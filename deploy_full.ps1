<#
.SYNOPSIS
    Script complet de deploiement du Job Scraper Alternance sur GCP.
    Execute ce script dans PowerShell depuis le dossier du projet.

.USAGE
    # Diagnostic seulement (voir ou on en est)
    .\deploy_full.ps1 -DiagOnly

    # Deploiement complet
    .\deploy_full.ps1

    # Test dry-run apres deploiement
    .\deploy_full.ps1 -TestOnly
#>

param(
    [switch]$DiagOnly,   # Juste verifier l'etat GCP
    [switch]$TestOnly    # Juste tester la function deja deployee
)

$ErrorActionPreference = "Continue"

# --- Configuration ---
$PROJECT_ID = "job-scraper-alternance"
$REGION = "europe-west1"
$FUNCTION_NAME = "job-scraper-alternance"
$SCHEDULER_NAME = "job-scraper-daily"
$SCHEDULE_CRON = "0 12 * * *"  # 1x/jour: 12h Buenos Aires
$SCHEDULE_TZ = "America/Argentina/Buenos_Aires"

# Couleurs pour l'affichage
function Write-OK    { param($msg) Write-Host "[OK] $msg" -ForegroundColor Green }
function Write-WARN  { param($msg) Write-Host "[!!] $msg" -ForegroundColor Yellow }
function Write-FAIL  { param($msg) Write-Host "[FAIL] $msg" -ForegroundColor Red }
function Write-STEP  { param($msg) Write-Host "`n=== $msg ===" -ForegroundColor Cyan }
function Write-INFO  { param($msg) Write-Host "    $msg" -ForegroundColor Gray }

# =====================================================
# ETAPE 0 : DIAGNOSTIC
# =====================================================
function Run-Diagnostic {
    Write-STEP "DIAGNOSTIC GCP"

    # 0.1 - gcloud installe ?
    Write-Host "`n--- Google Cloud SDK ---"
    try {
        $ver = gcloud --version 2>&1 | Select-Object -First 1
        Write-OK "Google Cloud SDK installe: $ver"
    } catch {
        Write-FAIL "Google Cloud SDK non installe !"
        Write-WARN "Installe-le depuis: https://cloud.google.com/sdk/docs/install"
        return $false
    }

    # 0.2 - Authentification
    Write-Host "`n--- Authentification ---"
    $authList = (gcloud auth list --format="value(account)" --filter="status:ACTIVE" 2>$null)
    if ($authList -and $authList -notlike "*ERROR*") {
        Write-OK "Connecte en tant que: $authList"
    } else {
        Write-FAIL "Pas authentifie !"
        Write-WARN "Execute: gcloud auth login"
        return $false
    }

    # 0.3 - Projet configure
    Write-Host "`n--- Projet GCP ---"
    $currentProject = (gcloud config get-value project 2>$null)
    if ($currentProject -eq $PROJECT_ID) {
        Write-OK "Projet actif: $currentProject"
    } elseif ($currentProject) {
        Write-WARN "Projet actif: $currentProject (attendu: $PROJECT_ID)"
        Write-INFO "Execute: gcloud config set project $PROJECT_ID"
    } else {
        Write-FAIL "Aucun projet configure !"
        Write-INFO "Execute: gcloud config set project $PROJECT_ID"
        return $false
    }

    # 0.4 - Facturation
    Write-Host "`n--- Facturation ---"
    $billing = (gcloud billing projects describe $PROJECT_ID --format="value(billingEnabled)" 2>$null)
    if ($billing -eq "True") {
        Write-OK "Facturation activee"
    } else {
        Write-FAIL "Facturation NON activee !"
        Write-WARN "Active-la sur: https://console.cloud.google.com/billing/linkedaccount?project=$PROJECT_ID"
        return $false
    }

    # 0.5 - APIs requises
    Write-Host "`n--- APIs requises ---"
    $requiredAPIs = @(
        "cloudfunctions.googleapis.com",
        "cloudscheduler.googleapis.com",
        "cloudbuild.googleapis.com",
        "run.googleapis.com",
        "aiplatform.googleapis.com",
        "cloudresourcemanager.googleapis.com"
    )

    $enabledAPIs = (gcloud services list --enabled --project=$PROJECT_ID --format="value(config.name)" 2>$null)
    $missingAPIs = @()

    foreach ($api in $requiredAPIs) {
        if ($enabledAPIs -contains $api) {
            Write-OK "$api"
        } else {
            Write-WARN "$api  --> MANQUANTE"
            $missingAPIs += $api
        }
    }

    if ($missingAPIs.Count -gt 0) {
        Write-Host "`n--- APIs manquantes ---" -ForegroundColor Yellow
        Write-INFO "Les APIs suivantes seront activees automatiquement lors du deploiement:"
        foreach ($api in $missingAPIs) {
            Write-INFO "  - $api"
        }
    }

    # 0.6 - Variables d'environnement (.env)
    Write-Host "`n--- Variables .env ---"
    $envFile = Join-Path $PSScriptRoot ".env"
    if (Test-Path $envFile) {
        Write-OK "Fichier .env trouve"
        $envContent = Get-Content $envFile -Raw
        $requiredVars = @(
            "FRANCE_TRAVAIL_CLIENT_ID",
            "FRANCE_TRAVAIL_CLIENT_SECRET",
            "GCP_PROJECT_ID",
            "NOTION_API_KEY",
            "NOTION_DATABASE_ID",
            "EMAIL_TO"
        )
        foreach ($v in $requiredVars) {
            if ($envContent -match "$v=.+") {
                Write-OK "$v"
            } else {
                Write-FAIL "$v  --> MANQUANTE dans .env"
            }
        }
    } else {
        Write-FAIL "Fichier .env introuvable !"
        return $false
    }

    # 0.7 & 0.8 - Skip if APIs are missing (gcloud hangs on disabled APIs)
    if ($missingAPIs.Count -eq 0) {
        # 0.7 - Function deja deployee ?
        Write-Host "`n--- Cloud Function existante ---"
        $existingFn = (gcloud functions list --gen2 --regions=$REGION --filter="name~$FUNCTION_NAME" --format="value(serviceConfig.uri)" --project=$PROJECT_ID 2>$null)
        if ($existingFn) {
            Write-OK "Function deja deployee: $existingFn"
        } else {
            Write-INFO "Aucune function deployee (premier deploiement)"
        }

        # 0.8 - Scheduler existant ?
        Write-Host "`n--- Cloud Scheduler ---"
        $existingSched = (gcloud scheduler jobs list --location=$REGION --filter="name~$SCHEDULER_NAME" --format="value(schedule)" --project=$PROJECT_ID 2>$null)
        if ($existingSched) {
            Write-OK "Scheduler existant: $existingSched"
        } else {
            Write-INFO "Aucun scheduler configure (sera cree)"
        }
    } else {
        Write-Host "`n--- Cloud Function / Scheduler ---"
        Write-INFO "Verification ignoree (APIs pas encore activees)"
    }

    Write-STEP "DIAGNOSTIC TERMINE"
    return @{ MissingAPIs = $missingAPIs }
}

# =====================================================
# ETAPE 1 : ACTIVER LES APIs MANQUANTES
# =====================================================
function Enable-MissingAPIs {
    param($missingAPIs)

    if ($missingAPIs.Count -eq 0) {
        Write-OK "Toutes les APIs sont deja activees"
        return $true
    }

    Write-STEP "ACTIVATION DES APIs MANQUANTES"
    Write-INFO "(cela peut prendre 1-2 minutes par API...)"

    $allOk = $true
    foreach ($api in $missingAPIs) {
        Write-INFO "Activation de $api ..."
        $output = gcloud services enable $api --project=$PROJECT_ID 2>&1
        if ($LASTEXITCODE -ne 0) {
            Write-FAIL "Echec activation de $api"
            Write-WARN "$output"
            $allOk = $false
        } else {
            Write-OK "$api activee"
        }
    }

    if (-not $allOk) {
        Write-FAIL "Certaines APIs n'ont pas pu etre activees."
        Write-WARN "Essaye manuellement: https://console.cloud.google.com/apis/library?project=$PROJECT_ID"
        return $false
    }

    Write-OK "Toutes les APIs activees avec succes"
    return $true
}

# =====================================================
# ETAPE 2 : CHARGER LES VARIABLES .env
# =====================================================
function Load-EnvVars {
    Write-STEP "CHARGEMENT DES VARIABLES .env"

    $envFile = Join-Path $PSScriptRoot ".env"
    $vars = @{}

    Get-Content $envFile | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith("#")) {
            $parts = $line -split "=", 2
            if ($parts.Count -eq 2) {
                $vars[$parts[0].Trim()] = $parts[1].Trim()
            }
        }
    }

    Write-OK "$($vars.Count) variables chargees"
    return $vars
}

# =====================================================
# ETAPE 3 : DEPLOYER LA CLOUD FUNCTION
# =====================================================
function Deploy-CloudFunction {
    param($vars)

    Write-STEP "DEPLOIEMENT DE LA CLOUD FUNCTION (Gen2)"
    Write-INFO "Cela peut prendre 3-5 minutes au premier deploiement..."

    # Construire la chaine de variables d'environnement
    $envString = @(
        "GCP_PROJECT_ID=$($vars['GCP_PROJECT_ID'])",
        "GCP_LOCATION=$REGION",
        "NOTION_API_KEY=$($vars['NOTION_API_KEY'])",
        "NOTION_DATABASE_ID=$($vars['NOTION_DATABASE_ID'])",
        "FRANCE_TRAVAIL_CLIENT_ID=$($vars['FRANCE_TRAVAIL_CLIENT_ID'])",
        "FRANCE_TRAVAIL_CLIENT_SECRET=$($vars['FRANCE_TRAVAIL_CLIENT_SECRET'])",
        "GMAIL_APP_PASSWORD=$($vars['GMAIL_APP_PASSWORD'])",
        "EMAIL_TO=$($vars['EMAIL_TO'])",
        "EMAIL_FROM=$($vars['EMAIL_FROM'])",
        "SCORE_THRESHOLD=$($vars['SCORE_THRESHOLD'])",
        "MAX_OFFERS_PER_SOURCE=$($vars['MAX_OFFERS_PER_SOURCE'])"
    ) -join ","

    # Deploy (output goes to console, not captured)
    gcloud functions deploy $FUNCTION_NAME `
        --gen2 `
        --runtime=python311 `
        --region=$REGION `
        --source=. `
        --entry-point=main `
        --trigger-http `
        --no-allow-unauthenticated `
        --memory=1024MB `
        --timeout=540s `
        --set-env-vars="$envString" `
        --project=$PROJECT_ID `
        2>$null

    if ($LASTEXITCODE -ne 0) {
        Write-FAIL "Echec du deploiement de la Cloud Function"
        exit 1
    }

    # Recuperer l'URL proprement (juste l'URI, pas tout le YAML)
    $functionUrl = (gcloud run services describe $FUNCTION_NAME `
        --region=$REGION `
        --format="value(status.url)" `
        --project=$PROJECT_ID 2>$null)

    if (-not $functionUrl) {
        # Fallback: essayer via functions list
        $functionUrl = (gcloud functions list --gen2 --regions=$REGION `
            --filter="name~$FUNCTION_NAME" `
            --format="value(serviceConfig.uri)" `
            --project=$PROJECT_ID 2>$null)
    }

    Write-OK "Function deployee: $functionUrl"
    return $functionUrl
}

# =====================================================
# ETAPE 4 : CONFIGURER CLOUD SCHEDULER
# =====================================================
function Setup-Scheduler {
    param($functionUrl)

    Write-STEP "CONFIGURATION DE CLOUD SCHEDULER"

    # Verifier si le scheduler existe deja (list est plus rapide que describe)
    $existing = (gcloud scheduler jobs list --location=$REGION --filter="name~$SCHEDULER_NAME" --format="value(name)" --project=$PROJECT_ID 2>$null)

    if ($existing -and $existing -notlike "*ERROR*" -and $existing -notlike "*NOT_FOUND*") {
        Write-INFO "Mise a jour du scheduler existant..."
        gcloud scheduler jobs update http $SCHEDULER_NAME `
            --schedule="$SCHEDULE_CRON" `
            --time-zone="$SCHEDULE_TZ" `
            --uri="$functionUrl" `
            --http-method=POST `
            --headers="Content-Type=application/json" `
            --message-body="{}" `
            --location=$REGION `
            --project=$PROJECT_ID `
            2>&1
    } else {
        Write-INFO "Creation d'un nouveau scheduler..."

        # Creer un service account pour le scheduler si besoin
        $saEmail = "scheduler-sa@$PROJECT_ID.iam.gserviceaccount.com"
        $saExists = gcloud iam service-accounts describe $saEmail --project=$PROJECT_ID 2>&1
        if ($saExists -like "*ERROR*" -or $saExists -like "*NOT_FOUND*") {
            Write-INFO "Creation du service account pour le scheduler..."
            gcloud iam service-accounts create scheduler-sa `
                --display-name="Cloud Scheduler SA" `
                --project=$PROJECT_ID 2>&1

            gcloud projects add-iam-policy-binding $PROJECT_ID `
                --member="serviceAccount:$saEmail" `
                --role="roles/cloudfunctions.invoker" `
                --project=$PROJECT_ID 2>&1

            # Pour Gen2 (Cloud Run)
            gcloud projects add-iam-policy-binding $PROJECT_ID `
                --member="serviceAccount:$saEmail" `
                --role="roles/run.invoker" `
                --project=$PROJECT_ID 2>&1
        }

        gcloud scheduler jobs create http $SCHEDULER_NAME `
            --schedule="$SCHEDULE_CRON" `
            --time-zone="$SCHEDULE_TZ" `
            --uri="$functionUrl" `
            --http-method=POST `
            --headers="Content-Type=application/json" `
            --message-body="{}" `
            --location=$REGION `
            --oidc-service-account-email="$saEmail" `
            --project=$PROJECT_ID `
            2>&1
    }

    if ($LASTEXITCODE -ne 0) {
        Write-WARN "Le scheduler n'a pas pu etre configure automatiquement."
        Write-INFO "Tu peux le faire manuellement sur: https://console.cloud.google.com/cloudscheduler?project=$PROJECT_ID"
    } else {
        Write-OK "Scheduler configure: $SCHEDULE_CRON ($SCHEDULE_TZ)"
    }
}

# =====================================================
# ETAPE 5 : TEST
# =====================================================
function Test-Function {
    Write-STEP "TEST DE LA FUNCTION"

    $functionUrl = gcloud functions describe $FUNCTION_NAME `
        --gen2 --region=$REGION `
        --format="value(serviceConfig.uri)" `
        --project=$PROJECT_ID 2>&1

    if (-not $functionUrl -or $functionUrl -like "*ERROR*") {
        Write-FAIL "Function non trouvee. Deploie-la d'abord."
        return
    }

    Write-INFO "URL: $functionUrl"
    Write-INFO "Lancement d'un test dry-run..."

    # Obtenir un token d'authentification
    $token = gcloud auth print-identity-token 2>&1

    $headers = @{
        "Authorization" = "Bearer $token"
        "Content-Type" = "application/json"
    }

    try {
        $response = Invoke-RestMethod -Uri $functionUrl `
            -Method POST `
            -Headers $headers `
            -Body '{"dry_run": true}' `
            -TimeoutSec 600

        Write-OK "Test reussi !"
        Write-Host ($response | ConvertTo-Json -Depth 5) -ForegroundColor White
    } catch {
        Write-FAIL "Erreur lors du test: $($_.Exception.Message)"
        Write-INFO "Tu peux tester manuellement:"
        Write-INFO "  gcloud functions call $FUNCTION_NAME --gen2 --region=$REGION --data='{`"dry_run`": true}'"
    }
}

# =====================================================
# MAIN
# =====================================================

Write-Host ""
Write-Host "=========================================" -ForegroundColor Magenta
Write-Host "  JOB SCRAPER ALTERNANCE - DEPLOIEMENT" -ForegroundColor Magenta
Write-Host "=========================================" -ForegroundColor Magenta

# Mode diagnostic seulement
if ($DiagOnly) {
    $result = Run-Diagnostic
    Write-Host ""
    exit 0
}

# Mode test seulement
if ($TestOnly) {
    Test-Function
    Write-Host ""
    exit 0
}

# --- Deploiement complet ---

# 0. Diagnostic
$diagResult = Run-Diagnostic
if ($diagResult -eq $false) {
    Write-FAIL "Le diagnostic a echoue. Corrige les erreurs ci-dessus et relance."
    exit 1
}

Write-Host ""
$confirm = Read-Host "Tout est OK. Lancer le deploiement ? (o/n)"
if ($confirm -ne "o" -and $confirm -ne "O" -and $confirm -ne "oui") {
    Write-Host "Deploiement annule." -ForegroundColor Yellow
    exit 0
}

# 1. Activer APIs manquantes
if ($diagResult -is [hashtable] -and $diagResult.MissingAPIs -and $diagResult.MissingAPIs.Count -gt 0) {
    $apiResult = Enable-MissingAPIs -missingAPIs $diagResult.MissingAPIs
    if ($apiResult -eq $false) {
        Write-FAIL "Impossible de continuer sans les APIs. Corrige les erreurs ci-dessus."
        exit 1
    }
}

# 2. Charger les variables
$vars = Load-EnvVars

# 3. Deployer la function
$functionUrl = Deploy-CloudFunction -vars $vars

# 4. Configurer le scheduler
Setup-Scheduler -functionUrl $functionUrl

# 5. Resultat final
Write-STEP "DEPLOIEMENT TERMINE"
Write-Host ""
Write-OK "Cloud Function: $functionUrl"
Write-OK "Scheduler: Tous les jours a 8h00 (Europe/Paris)"
Write-Host ""
Write-INFO "Commandes utiles:"
Write-INFO "  # Tester (dry-run)"
Write-INFO "  .\deploy_full.ps1 -TestOnly"
Write-INFO ""
Write-INFO "  # Voir les logs"
Write-INFO "  gcloud functions logs read $FUNCTION_NAME --gen2 --region=$REGION --limit=50"
Write-INFO ""
Write-INFO "  # Forcer une execution du scheduler"
Write-INFO "  gcloud scheduler jobs run $SCHEDULER_NAME --location=$REGION"
Write-INFO ""
Write-INFO "  # Dashboard"
Write-INFO "  https://console.cloud.google.com/functions/details/$REGION/$FUNCTION_NAME?project=$PROJECT_ID"
Write-Host ""
