"""Altays Progiciels ATS — *.altays-progiciels.com.

Used by SNCF, Naval Group, etc. Pattern : multi-step form starting with email-only
then full profile + CV upload. Often requires existing account.
"""
import json


def build_js(url: str, profile: dict, cv_path: str, ldm_path: str = "") -> str:
    return (
        'async page => { '
        f'await page.goto({json.dumps(url)}, {{waitUntil:"domcontentloaded", timeout:30000}}); '
        'await page.waitForTimeout(5500); '
        # Click postuler/apply
        'await page.evaluate(() => { const a = Array.from(document.querySelectorAll("a, button")).find(b => b.offsetParent !== null && /postul|candidat|apply/i.test((b.innerText||""))); if (a) a.click(); }); '
        'await page.waitForTimeout(4000); '
        # Fill commonly named fields
        f'try {{ await page.fill("input[name*=email], input[type=email]", {json.dumps(profile["email"])}); }} catch(e) {{}} '
        f'try {{ await page.fill("input[name*=nom]:not([name*=prenom]), input[name*=Lastname]", {json.dumps(profile["lastname"])}); }} catch(e) {{}} '
        f'try {{ await page.fill("input[name*=prenom], input[name*=Firstname]", {json.dumps(profile["firstname"])}); }} catch(e) {{}} '
        f'try {{ await page.fill("input[name*=phone], input[name*=tel]", {json.dumps(profile["phone"])}); }} catch(e) {{}} '
        # Civility
        'try { await page.selectOption("select[name*=civ]", { label: "Monsieur" }); } catch(e) {} '
        # CV
        f'try {{ await page.setInputFiles("input[type=file]:first-of-type", {json.dumps(cv_path)}); }} catch(e) {{}} '
        'await page.waitForTimeout(2500); '
        # CGU
        'await page.evaluate(() => { Array.from(document.querySelectorAll("input[type=checkbox]")).forEach(c => { if (c.offsetParent !== null && !c.checked) c.click(); }); }); '
        'await page.waitForTimeout(1000); '
        # Submit
        'await page.evaluate(() => { const b = Array.from(document.querySelectorAll("button[type=submit], input[type=submit]")).find(x => x.offsetParent !== null && /envoy|valider|postul|submit|suivant/i.test((x.innerText||x.value||""))); if (b) b.click(); }); '
        'await page.waitForTimeout(8000); '
        'const finalUrl = page.url(); '
        'const body = await page.evaluate(() => document.body.innerText.slice(0,3000)); '
        'const success = /candidature.*envoy|merci|f[ée]licitations|votre candidature.*re[çc]ue/i.test(body); '
        'return {ok: success, finalUrl}; '
        '}'
    )
