"""Taleez ATS — taleez.com/apply/<slug>.

Used by Bertin Technologies, multiple French SMEs. Angular Material form
with combo-boxes that don't accept JS clicks.

Strategy: fill plain inputs + use native setter for selects + force submit.
"""
import json


def build_js(url: str, profile: dict, cv_path: str, ldm_text: str = "") -> str:
    motivation_fill = ""
    if ldm_text:
        motivation_fill = (
            f'try {{ await page.fill("textarea", {json.dumps(ldm_text[:1500])}); }} catch(e) {{}} '
        )
    return (
        'async page => { '
        f'await page.goto({json.dumps(url)}, {{waitUntil:"domcontentloaded", timeout:30000}}); '
        'await page.waitForTimeout(6000); '
        # Plain inputs
        f'try {{ await page.fill("input[name=fname]", {json.dumps(profile["firstname"])}); }} catch(e) {{}} '
        f'try {{ await page.fill("input[name=lname]", {json.dumps(profile["lastname"])}); }} catch(e) {{}} '
        f'try {{ await page.fill("input[name=email]", {json.dumps(profile["email"])}); }} catch(e) {{}} '
        # Phone (placeholder pattern)
        f'try {{ await page.fill("input[placeholder*=\\"06 12 34\\"]", {json.dumps(profile["phone"])}); }} catch(e) {{}} '
        # LinkedIn
        f'try {{ await page.fill("input[type=url]", {json.dumps(profile.get("linkedin", ""))}); }} catch(e) {{}} '
        # Textarea (message/motivation) comes from the current generated LDM.
        f'{motivation_fill}'
        # CV upload
        f'try {{ await page.setInputFiles("input[type=file]:first-of-type", {json.dumps(cv_path)}); }} catch(e) {{}} '
        'await page.waitForTimeout(3000); '
        # Check consent
        'await page.evaluate(() => { Array.from(document.querySelectorAll("input[type=checkbox]")).forEach(c => { if (c.offsetParent !== null && !c.checked) c.click(); }); }); '
        'await page.waitForTimeout(1000); '
        # Submit
        'await page.evaluate(() => { const b = Array.from(document.querySelectorAll("button[type=submit]")).find(x => x.offsetParent !== null && /envoy|submit|postul/i.test((x.innerText||""))); if (b) { b.scrollIntoView({block:"center"}); b.click(); } }); '
        'await page.waitForTimeout(8000); '
        'const finalUrl = page.url(); '
        'const body = await page.evaluate(() => document.body.innerText.slice(0,3000)); '
        'const success = /merci|votre candidature.*envoy[ée]|application.*received|thank.*for.*applying/i.test(body) || /confirmation|thanks/i.test(finalUrl); '
        'return {ok: success, finalUrl}; '
        '}'
    )
