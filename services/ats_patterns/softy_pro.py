"""Softy.pro ATS — *.softy.pro.

Used by Valeco, CLS, Group Carso, etc. Magic link via Gmail OR direct apply.

Strategy:
  - If user has session cookie → direct apply via /candidat/postuler/<id> flow
  - Else → can't fully auto without magic link click
"""
import json


def build_js(url: str, profile: dict, cv_path: str, ldm_path: str = "") -> str:
    return (
        'async page => { '
        f'await page.goto({json.dumps(url)}, {{waitUntil:"domcontentloaded", timeout:30000}}); '
        'await page.waitForTimeout(5000); '
        # Click POSTULER button (Softy uses caps)
        'await page.evaluate(() => { const b = Array.from(document.querySelectorAll("button, a")).find(x => x.offsetParent !== null && /^POSTULER$/i.test((x.innerText||"").trim())); if (b) { b.scrollIntoView({block:"center"}); b.click(); } }); '
        'await page.waitForTimeout(6000); '
        # CV file (Softy uses #cv_add_file or generic input[type=file])
        f'try {{ await page.setInputFiles("#cv_add_file, input[type=file]:first-of-type", {json.dumps(cv_path)}); }} catch(e) {{}} '
        'await page.waitForTimeout(5000); '
        # Fill basics if visible (logged-in users may skip these)
        f'try {{ await page.fill("input[name=fname], #firstname", {json.dumps(profile["firstname"])}); }} catch(e) {{}} '
        f'try {{ await page.fill("input[name=lname], #lastname", {json.dumps(profile["lastname"])}); }} catch(e) {{}} '
        f'try {{ await page.fill("input[name=email], #email, input[type=email]", {json.dumps(profile["email"])}); }} catch(e) {{}} '
        # Check CGU
        'await page.evaluate(() => { Array.from(document.querySelectorAll("input[type=checkbox]")).forEach(c => { if (c.offsetParent !== null && !c.checked) c.click(); }); }); '
        'await page.waitForTimeout(1000); '
        # VALIDER or ENVOYER (multi-step)
        'await page.evaluate(() => { const b = Array.from(document.querySelectorAll("a, button, input[type=submit]")).find(x => x.offsetParent !== null && /^(VALIDER|ÉTAPE SUIVANTE|VALIDER ET CONTINUER)$/i.test((x.innerText||x.value||"").trim())); if (b) b.click(); }); '
        'await page.waitForTimeout(5000); '
        # ENVOYER final
        'await page.evaluate(() => { const b = Array.from(document.querySelectorAll("a, button, input[type=submit]")).find(x => x.offsetParent !== null && /^(ENVOYER|Envoyer|Postuler|Envoyer ma candidature)$/i.test((x.innerText||x.value||"").trim())); if (b) b.click(); }); '
        'await page.waitForTimeout(7000); '
        'const finalUrl = page.url(); '
        'const body = await page.evaluate(() => document.body.innerText.slice(0,3000)); '
        'const success = /Votre candidature.*envoy|candidature.*envoy[ée]|merci|f[ée]licitations|confirmation.*candidat/i.test(body); '
        'return {ok: success, finalUrl}; '
        '}'
    )
