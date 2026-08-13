"""Lever ATS pattern — jobs.lever.co/<company>/<id>.

Form structure standard :
  - input[name=name] : full name
  - input[name=email] : email
  - input[name=phone] : phone (optional)
  - input[name=org] : current org (optional)
  - input[name=urls[LinkedIn]] : LinkedIn URL (optional)
  - input[name=resume] : CV file
  - textarea[name=comments] : cover letter / message (optional)
  - button[type=submit] : Apply / Submit application

Success signal : URL contains '/thanks' OR page contains "Thank you" / "Thanks for applying"
"""
import json
import re


def build_js(url: str, profile: dict, cv_path: str, ldm_text: str = "") -> str:
    """Build the JS to run via playwright-cli run-code for Lever apply."""
    fullname = f"{profile['firstname']} {profile['lastname']}"
    return (
        'async page => { '
        f'await page.goto({json.dumps(url)}, {{waitUntil:"domcontentloaded", timeout:30000}}); '
        'await page.waitForTimeout(4500); '
        # Find apply button if not on form already
        'const onForm = !!document.querySelector("input[name=name], input[name=email]"); '
        'if (!onForm) { '
        '  await page.evaluate(() => { const a = Array.from(document.querySelectorAll("a, button")).find(b => /apply|postul/i.test((b.innerText||""))); if (a) a.click(); }); '
        '  await page.waitForTimeout(4500); '
        '} '
        # Fill
        f'try {{ await page.fill("input[name=name]", {json.dumps(fullname)}); }} catch(e) {{}} '
        f'try {{ await page.fill("input[name=email]", {json.dumps(profile["email"])}); }} catch(e) {{}} '
        f'try {{ await page.fill("input[name=phone]", {json.dumps(profile["phone"])}); }} catch(e) {{}} '
        f'try {{ await page.fill("input[name=\\"urls[LinkedIn]\\"]", {json.dumps(profile.get("linkedin", ""))}); }} catch(e) {{}} '
        # CV upload
        f'try {{ await page.setInputFiles("input[name=resume]", {json.dumps(cv_path)}); }} catch(e) {{ return {{ok:false, err:"cv:"+e.message.slice(0,60)}}; }} '
        'await page.waitForTimeout(3000); '
        # Cover letter
        f'try {{ await page.fill("textarea[name=comments]", {json.dumps(ldm_text[:1500])}); }} catch(e) {{}} '
        # Submit
        'await page.evaluate(() => { const b = Array.from(document.querySelectorAll("button[type=submit]")).find(x => x.offsetParent !== null); if (b) { b.scrollIntoView({block:"center"}); b.click(); } }); '
        'await page.waitForTimeout(8000); '
        'const finalUrl = page.url(); '
        'const body = await page.evaluate(() => document.body.innerText.slice(0,2500)); '
        'const success = /thanks|thank you|submitted|application received|merci|candidature.*reçue/i.test(body) || /thanks/i.test(finalUrl); '
        'return {ok: success, finalUrl}; '
        '}'
    )
