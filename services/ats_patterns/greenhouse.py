"""Greenhouse ATS pattern — boards.greenhouse.io/<company>/jobs/<id>.

Form fields :
  - input#first_name
  - input#last_name
  - input#email
  - input#phone (optional)
  - input#resume (file)
  - textarea#cover_letter (optional)
  - submit button: input[type=submit][value=Submit] OR button:has-text("Submit application")

Success signal : URL contains '/application_confirmation' OR text "thanks" / "application has been received"
"""
import json


def build_js(url: str, profile: dict, cv_path: str, ldm_text: str = "") -> str:
    return (
        'async page => { '
        f'await page.goto({json.dumps(url)}, {{waitUntil:"domcontentloaded", timeout:30000}}); '
        'await page.waitForTimeout(4500); '
        # Click apply if necessary
        'const onForm = !!document.querySelector("#first_name, input[name*=first_name]"); '
        'if (!onForm) { '
        '  await page.evaluate(() => { const a = Array.from(document.querySelectorAll("a, button")).find(b => /apply for this job|apply now|postul/i.test((b.innerText||""))); if (a) a.click(); }); '
        '  await page.waitForTimeout(4500); '
        '} '
        f'try {{ await page.fill("#first_name", {json.dumps(profile["firstname"])}); }} catch(e) {{}} '
        f'try {{ await page.fill("#last_name", {json.dumps(profile["lastname"])}); }} catch(e) {{}} '
        f'try {{ await page.fill("#email", {json.dumps(profile["email"])}); }} catch(e) {{}} '
        f'try {{ await page.fill("#phone", {json.dumps(profile["phone"])}); }} catch(e) {{}} '
        f'try {{ await page.setInputFiles("#resume", {json.dumps(cv_path)}); }} catch(e) {{}} '
        'await page.waitForTimeout(3000); '
        f'try {{ await page.fill("#cover_letter", {json.dumps(ldm_text[:1500])}); }} catch(e) {{}} '
        'await page.evaluate(() => { const b = Array.from(document.querySelectorAll("button[type=submit], input[type=submit]")).find(x => x.offsetParent !== null && /submit|apply|postul|envoy/i.test((x.innerText||x.value||""))); if (b) { b.scrollIntoView({block:"center"}); b.click(); } }); '
        'await page.waitForTimeout(8000); '
        'const finalUrl = page.url(); '
        'const body = await page.evaluate(() => document.body.innerText.slice(0,2500)); '
        'const success = /thanks|thank you|application.*received|application has been submitted|merci|candidature.*reçue/i.test(body) || /confirmation|thanks/i.test(finalUrl); '
        'return {ok: success, finalUrl}; '
        '}'
    )
