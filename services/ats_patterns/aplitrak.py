"""Aplitrak ATS (Talent-Soft) — *.aplitrak.com.

Pattern testé pour CNOUS / ANR / Inserm style. Form structure:
  - select#civilite : Mr/Mme
  - input#nom
  - input#prenom
  - input#email
  - input#tel
  - input[type=file] : CV (et parfois LDM)
  - checkbox CGU
  - button[type=submit] : Envoyer / Valider

Success: page contains "candidature envoyée" / "merci" / URL contains 'confirmation'.
"""
import json


def build_js(url: str, profile: dict, cv_path: str, ldm_path: str = "") -> str:
    has_ldm = bool(ldm_path)
    return (
        'async page => { '
        f'await page.goto({json.dumps(url)}, {{waitUntil:"domcontentloaded", timeout:30000}}); '
        'await page.waitForTimeout(5000); '
        # Click apply if necessary
        'const onForm = !!document.querySelector("input[name*=email], #email"); '
        'if (!onForm) { '
        '  await page.evaluate(() => { const a = Array.from(document.querySelectorAll("a, button")).find(b => /postul|candidat|apply/i.test((b.innerText||""))); if (a) a.click(); }); '
        '  await page.waitForTimeout(4000); '
        '} '
        # Civility
        'try { await page.selectOption("select#civilite, select[name=civilite], select[name*=Civilite]", { label: "Monsieur" }); } catch(e) {} '
        f'try {{ await page.fill("input#nom, input[name=nom], input[name*=Nom]", {json.dumps(profile["lastname"])}); }} catch(e) {{}} '
        f'try {{ await page.fill("input#prenom, input[name=prenom], input[name*=Prenom]", {json.dumps(profile["firstname"])}); }} catch(e) {{}} '
        f'try {{ await page.fill("input#email, input[name=email], input[type=email]", {json.dumps(profile["email"])}); }} catch(e) {{}} '
        f'try {{ await page.fill("input#tel, input[name=tel], input[name*=tele]", {json.dumps(profile["phone"])}); }} catch(e) {{}} '
        # Upload CV
        f'try {{ await page.setInputFiles("input[type=file]:first-of-type, input[name*=cv], input[name*=CV]", {json.dumps(cv_path)}); }} catch(e) {{}} '
        'await page.waitForTimeout(2500); '
        # Upload LDM
        + (f'try {{ const files = await page.locator("input[type=file]").all(); if (files.length > 1) await files[1].setInputFiles({json.dumps(ldm_path)}); }} catch(e) {{}} await page.waitForTimeout(2000); ' if has_ldm else '')
        + 'await page.evaluate(() => { Array.from(document.querySelectorAll("input[type=checkbox]")).forEach(c => { if (c.offsetParent !== null && !c.checked) c.click(); }); }); '
        'await page.waitForTimeout(1000); '
        # Submit
        'await page.evaluate(() => { const b = Array.from(document.querySelectorAll("button[type=submit], input[type=submit]")).find(x => x.offsetParent !== null && /envoy|valider|postul|submit/i.test((x.innerText||x.value||""))); if (b) { b.scrollIntoView({block:"center"}); b.click(); } }); '
        'await page.waitForTimeout(8000); '
        'const finalUrl = page.url(); '
        'const body = await page.evaluate(() => document.body.innerText.slice(0, 3000)); '
        'const success = /candidature.*envoy|merci|f[ée]licitations|votre candidature.*re[çc]ue|application.*received/i.test(body) || /confirmation|merci|thanks/i.test(finalUrl); '
        'return {ok: success, finalUrl}; '
        '}'
    )
