"""Vision-based job apply — Claude Sonnet 4.6 analyzes form screenshot.

Workflow per offer:
  1. playwright open URL
  2. (If detail page) Click Apply button via Claude analysis
  3. Take screenshot + HTML snapshot of inputs/buttons
  4. Claude vision: returns JSON action list to fill + submit
  5. Execute actions
  6. Take post-submit screenshot
  7. Claude vision: "Did the application succeed?"
  8. Return ok=True/False + reason

Prompt caching is used on the system prompt (profile + CV paths) to reduce cost.
"""
from __future__ import annotations
import os
import sys
import json
import base64
import subprocess
import re
from datetime import datetime
from typing import Optional

from dotenv import load_dotenv
load_dotenv()
import anthropic
from anthropic import Anthropic

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PW = r"playwright-cli"
SESSION = "claude-wttj"
MODEL = os.environ.get("ANTHROPIC_VISION_MODEL", "claude-sonnet-4-6")
SCREENSHOTS_DIR = os.path.join(ROOT, ".tmp", "vision_screenshots")
os.makedirs(SCREENSHOTS_DIR, exist_ok=True)

CV_VISUAL = os.path.join(ROOT, ".playwright-cli-claude", "CV_Candidat.pdf").replace("\\", "/")
CV_ATS = os.path.join(ROOT, ".playwright-cli-claude", "CV_Candidat_ATS.pdf").replace("\\", "/")
LDM_PATH = os.path.join(ROOT, ".playwright-cli-claude", "LDM_Candidat.pdf").replace("\\", "/")
PHOTO_PATH = "C:/Users/you/OneDrive/Desktop/ALTERNANCE - STAGE/ALTERNANCE/photo.png"

PROFILE_SYSTEM = """You are an expert at filling out job application web forms automatically. You will be shown screenshots and HTML snippets of job application pages.

CANDIDATE PROFILE (Prénom Nom):
- Full name: Prénom Nom
- First name: Prénom
- Last name: Nom
- Civility: Mr / Monsieur
- Email: you@example.com
- Phone: +33600000000 (or 0600000000 if no +)
- Birth date: 1 May 2004 (or 27/05/2004 — DD/MM/YYYY)
- Nationality: Française / French
- Address: 1 rue Exemple, 75001 VotreVille, France
- City for forms: VotreVille (66000) or "VotreVille" depending on field
- Region: Occitanie
- LinkedIn: https://www.linkedin.com/in/your-handle/
- GitHub: https://github.com/Prénom-NOM
- Website: https://your-project.example
- Driving license: B
- Marital status: Célibataire / Single
- Languages: Français (natif), Anglais B2 (TOEIC), Espagnol B2
- Education level: Bac+5 / Master 2 / Ingénieur (currently 5th year Votre École, Computer Science & AI)
- Job target: alternance / contrat d'apprentissage (October 2026 to September 2027)
- Job preferred title: Ingénieur IA / Data Scientist / Data Engineer
- Salary expectation: 22000 EUR/an or "à négocier"
- Availability: October 2026
- Mobility: France entière (préférence Sud)
- Experience: founder VotreProjet (SaaS B2G RAG Mistral AI, depuis 12/2025), Votre Micro-Entreprise freelance (n8n, OCR, depuis 01/2025)
- Education: Votre École Cycle Ingé IA (2024-2027) Angers, CPGE MPSI/MP (2022-2024) VotreVille, Bac (2022)
- Skills: Python, PyTorch, Scikit-learn, LLM (Mistral, OpenAI), RAG, Prompt Engineering, Next.js, TypeScript, Supabase, Docker, Git, SQL, n8n, OCR
- Cover letter (LDM): use a brief motivation if needed (max 1500 chars):
  "Étudiant-ingénieur en 5e année à l'Votre École (spécialité IA), je recherche un contrat d'apprentissage 1 an (oct 2026 - sept 2027). Fondateur de VotreProjet (SaaS B2G RAG/Mistral), consultant Votre Micro-Entreprise (n8n/OCR/IA). CPGE MPSI/MP + Erasmus Riga + Santiago. Stack Python/PyTorch/LLM/RAG/Next.js. Très intéressé par votre offre — disponible pour échanger."

FILE PATHS (for upload actions):
- CV PDF (visual): %s
- CV PDF (ATS plain text): %s
- LDM PDF: %s
- Photo PNG: %s

CV SELECTION RULE:
- If site looks like big company / ATS (Workday, SuccessFactors, Talent-Soft, etc) → use CV ATS
- If site looks like small/medium PME with native form → use CV visual

YOUR OUTPUT FORMAT (strict JSON):
{
  "actions": [
    {"type": "click", "selector": "...", "description": "what this clicks"},
    {"type": "fill", "selector": "...", "value": "...", "description": "..."},
    {"type": "select", "selector": "...", "value": "...", "description": "..."},
    {"type": "check", "selector": "...", "description": "..."},
    {"type": "upload", "selector": "...", "path": "/path/to/file", "description": "..."},
    {"type": "wait", "ms": 2000},
    {"type": "submit_button", "selector": "...", "description": "the final submit button"}
  ],
  "ats_type": "lever | greenhouse | workday | smartrecruiters | custom | unknown",
  "feasibility": "easy | medium | hard | impossible",
  "notes": "anything important"
}

RULES:
1. CSS selectors should be precise (id, name, or text matchers). Use 'input[name="email"]' style.
2. For text-based selectors use Playwright syntax: 'text="Postuler"' or 'button:has-text("Apply")'.
3. If page is a job description (not a form), first action is click apply button.
4. If page requires login/signup → return {"feasibility": "impossible", "notes": "needs signup"}.
5. If page is Workday or SmartRecruiters fingerprint → {"feasibility": "impossible"}.
6. Always include the final submit_button action last.
7. NEVER hallucinate selectors — only use what's visible in screenshot/HTML.
8. Return ONLY the JSON, no explanation outside.
""" % (CV_VISUAL, CV_ATS, LDM_PATH, PHOTO_PATH)


def _client():
    return Anthropic()


def take_screenshot(page_id: str = "current") -> str:
    """Take screenshot via playwright-cli, return base64."""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(SCREENSHOTS_DIR, f"{page_id}_{ts}.png")
    proc = subprocess.run(
        [PW, f"-s={SESSION}", "screenshot", path, "--full-page=false"],
        capture_output=True, text=True, timeout=30, encoding="utf-8", errors="strict"
    )
    if not os.path.exists(path):
        # fallback : ask page to screenshot itself
        js = f'async page => {{ await page.screenshot({{path: {json.dumps(path)}, fullPage: false}}); return {{ok:true}}; }}'
        subprocess.run([PW, "--raw", f"-s={SESSION}", "run-code", js], capture_output=True, text=True, timeout=30)
    if not os.path.exists(path):
        return ""
    with open(path, "rb") as f:
        return base64.standard_b64encode(f.read()).decode("ascii"), path
    return "", path


def get_page_inputs() -> str:
    """Extract visible inputs/buttons HTML structure as text."""
    js = (
        'async page => { '
        'const elements = Array.from(document.querySelectorAll("input, textarea, select, button, a")).filter(e => e.offsetParent !== null); '
        'const data = elements.slice(0, 50).map(e => { '
        '  const lbl = e.closest("label")?.innerText || ""; '
        '  const lblFor = e.id ? (document.querySelector(`label[for="${e.id}"]`)?.innerText || "") : ""; '
        '  return { '
        '    tag: e.tagName, '
        '    id: e.id || "", '
        '    name: e.name || "", '
        '    type: e.type || "", '
        '    placeholder: (e.placeholder || "").slice(0, 40), '
        '    label: (lbl || lblFor).slice(0, 60), '
        '    text: (e.innerText || "").slice(0, 40), '
        '    href: e.href || "", '
        '    required: e.required || false '
        '  }; '
        '}); '
        'return {url: location.href, title: document.title, inputs: data}; '
        '}'
    )
    proc = subprocess.run([PW, "--raw", f"-s={SESSION}", "run-code", js], capture_output=True, text=True, timeout=30, encoding="utf-8", errors="strict")
    out = (proc.stdout or "").strip()
    if out.startswith("{"):
        try:
            return json.loads(out)
        except:
            pass
    return {"url": "?", "title": "?", "inputs": [], "raw": out[:300]}


def ask_claude_vision(b64_screenshot: str, page_data: dict, system_prompt: str = PROFILE_SYSTEM) -> dict:
    """Ask Claude what to do with this form."""
    client = _client()
    inputs_str = json.dumps(page_data, ensure_ascii=False, indent=2)[:6000]
    user_msg_text = (
        f"Job offer URL: {page_data.get('url', '?')}\n"
        f"Page title: {page_data.get('title', '?')}\n\n"
        f"Visible elements (inputs/buttons):\n```json\n{inputs_str}\n```\n\n"
        "Please return the JSON action list to fill and submit this form (or click apply if it's a description page)."
    )
    content = []
    if b64_screenshot:
        content.append({
            "type": "image",
            "source": {"type": "base64", "media_type": "image/png", "data": b64_screenshot}
        })
    content.append({"type": "text", "text": user_msg_text})

    response = client.messages.create(
        model=MODEL,
        max_tokens=3000,
        system=[{"type": "text", "text": system_prompt, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": content}],
    )
    text = response.content[0].text
    # Extract JSON
    m = re.search(r"\{[\s\S]+\}", text)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            pass
    return {"actions": [], "feasibility": "error", "notes": f"Could not parse JSON: {text[:200]}"}


def verify_success(b64_screenshot: str, page_data: dict) -> dict:
    """Ask Claude if the page shows a successful application."""
    client = _client()
    inputs_str = json.dumps(page_data, ensure_ascii=False)[:3000]
    user_msg_text = (
        f"URL: {page_data.get('url', '?')}\n"
        f"Title: {page_data.get('title', '?')}\n\n"
        f"Page elements (preview):\n```json\n{inputs_str}\n```\n\n"
        "Did the job application succeed? Return JSON:\n"
        "{\"success\": true|false, \"reason\": \"...\", \"signals\": [\"...\"]}\n\n"
        "Success signals = 'thank you', 'merci', 'candidature envoyée', 'reçu', confirmation page, etc.\n"
        "Fail signals = error message, form still visible, redirect to login, etc."
    )
    content = []
    if b64_screenshot:
        content.append({
            "type": "image",
            "source": {"type": "base64", "media_type": "image/png", "data": b64_screenshot}
        })
    content.append({"type": "text", "text": user_msg_text})

    response = client.messages.create(
        model=MODEL,
        max_tokens=500,
        messages=[{"role": "user", "content": content}],
    )
    text = response.content[0].text
    m = re.search(r"\{[\s\S]+?\}", text)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            pass
    return {"success": False, "reason": f"parse_error: {text[:200]}"}


def execute_action(action: dict) -> dict:
    """Execute one playwright action via run-code."""
    t = action.get("type", "")
    sel = action.get("selector", "")
    val = action.get("value", "")
    path = action.get("path", "")

    if t == "wait":
        ms = action.get("ms", 1000)
        js = f'async page => {{ await page.waitForTimeout({ms}); return {{ok:true}}; }}'
    elif t == "fill":
        js = (
            f'async page => {{ try {{ const expected = {json.dumps(val)}; '
            f'const field = page.locator({json.dumps(sel)}).first(); '
            'await field.fill(expected); const actual = await field.inputValue(); '
            'if (actual !== expected) return {ok:false, utf8:false, err:"DOM value differs from source"}; '
            'return {ok:true, utf8:true}; '
            '} catch(e) { return {ok:false, err:e.message.slice(0,100)}; } }'
        )
    elif t == "select":
        js = f'async page => {{ try {{ await page.selectOption({json.dumps(sel)}, {json.dumps(val)}); return {{ok:true}}; }} catch(e) {{ try {{ await page.selectOption({json.dumps(sel)}, {{label: {json.dumps(val)}}}); return {{ok:true}}; }} catch(e2) {{ return {{ok:false, err:e.message.slice(0,100)}}; }} }} }}'
    elif t == "check":
        js = f'async page => {{ try {{ await page.locator({json.dumps(sel)}).check({{force:true}}); return {{ok:true}}; }} catch(e) {{ return {{ok:false, err:e.message.slice(0,100)}}; }} }}'
    elif t == "upload":
        js = f'async page => {{ try {{ await page.setInputFiles({json.dumps(sel)}, {json.dumps(path)}); return {{ok:true}}; }} catch(e) {{ return {{ok:false, err:e.message.slice(0,100)}}; }} }}'
    elif t == "submit_button":
        gate = subprocess.run(
            [sys.executable, os.path.join(ROOT, "scripts", "pre_submit_gate.py")],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="strict",
            cwd=ROOT,
        )
        if gate.returncode != 0:
            return {"ok": False, "err": "pre_submit_gate blocked", "gate": gate.stderr.strip()}
        js = f'async page => {{ try {{ await page.locator({json.dumps(sel)}).first().click({{timeout:5000, force:true}}); return {{ok:true}}; }} catch(e) {{ return {{ok:false, err:e.message.slice(0,100)}}; }} }}'
    elif t == "click":
        js = f'async page => {{ try {{ await page.locator({json.dumps(sel)}).first().click({{timeout:5000, force:true}}); return {{ok:true}}; }} catch(e) {{ try {{ await page.evaluate(() => {{ const e = document.querySelector({json.dumps(sel)}); if (e) e.click(); }}); return {{ok:true, fallback:true}}; }} catch(e2) {{ return {{ok:false, err:e.message.slice(0,100)}}; }} }} }}'
    else:
        return {"ok": False, "err": f"unknown action type: {t}"}

    proc = subprocess.run([PW, "--raw", f"-s={SESSION}", "run-code", js], capture_output=True, text=True, timeout=20, encoding="utf-8", errors="strict")
    out = (proc.stdout or "").strip()
    if out.startswith("{"):
        try:
            return json.loads(out)
        except:
            pass
    return {"ok": False, "raw": out[:200]}


def apply_with_vision(url: str, max_rounds: int = 2) -> dict:
    """Main apply function. Returns {ok, reason, ats_type, actions_executed}."""
    # 1. Open URL
    goto_js = (
        f'async page => {{ '
        f'await page.goto({json.dumps(url)}, {{waitUntil:"domcontentloaded", timeout:30000}}); '
        f'await page.waitForTimeout(5000); '
        f'return {{url: page.url(), title: await page.title()}}; '
        f'}}'
    )
    subprocess.run([PW, "--raw", f"-s={SESSION}", "run-code", goto_js], capture_output=True, text=True, timeout=60, encoding="utf-8", errors="strict")

    log = {"url": url, "rounds": []}

    for round_idx in range(max_rounds):
        page_data = get_page_inputs()
        b64, screenshot_path = "", ""
        try:
            b64_tuple = take_screenshot(f"round{round_idx}")
            if isinstance(b64_tuple, tuple):
                b64, screenshot_path = b64_tuple
            else:
                b64 = b64_tuple
        except Exception as e:
            log["rounds"].append({"err": f"screenshot: {e}"})

        # Ask Claude for action plan
        plan = ask_claude_vision(b64, page_data)
        log["rounds"].append({"round": round_idx, "plan_meta": {k: v for k, v in plan.items() if k != "actions"}, "actions_count": len(plan.get("actions", []))})

        feas = plan.get("feasibility", "")
        if feas == "impossible":
            return {"ok": False, "reason": plan.get("notes", "impossible"), "ats": plan.get("ats_type", "?"), "log": log}

        actions = plan.get("actions", [])
        if not actions:
            return {"ok": False, "reason": "no actions returned", "log": log}

        # Execute each action
        for act in actions:
            r = execute_action(act)
            log["rounds"][-1].setdefault("results", []).append({"action": act.get("description", act.get("type")), "ok": r.get("ok", False)})
            import time as _t; _t.sleep(0.5)

        # After actions, take new screenshot + check for verification
        import time as _t; _t.sleep(3)
        page_data_after = get_page_inputs()
        try:
            after_tuple = take_screenshot(f"round{round_idx}_after")
            b64_after = after_tuple[0] if isinstance(after_tuple, tuple) else after_tuple
        except Exception:
            b64_after = ""

        verify = verify_success(b64_after, page_data_after)
        log["rounds"][-1]["verify"] = verify

        if verify.get("success"):
            return {"ok": True, "reason": verify.get("reason", "verified"), "ats": plan.get("ats_type", "?"), "log": log, "url_final": page_data_after.get("url")}

        # If failed but form still visible → continue to next round (Claude may complete remaining fields)
        if round_idx < max_rounds - 1:
            continue

    return {"ok": False, "reason": "max rounds reached without success", "log": log}


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8", errors="strict")
    if len(sys.argv) < 2:
        print("Usage: py services/vision_apply.py <offer_url>")
        sys.exit(1)
    url = sys.argv[1]
    print(f"[VISION] Applying to {url}")
    result = apply_with_vision(url)
    print(json.dumps(result, indent=2, ensure_ascii=False))
