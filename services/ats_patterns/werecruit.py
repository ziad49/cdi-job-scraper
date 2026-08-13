"""werecruit.io ATS pattern — careers.werecruit.io/<company>/offres/<slug>-<id>.

Testé Carso le 25/05 (success). Form structure:
  - input#checkbox-2 : Monsieur radio
  - input#lastName
  - input#firstName
  - input#email
  - input#phone (tel)
  - select[name=availability] : disponibility (AVAILABILITY_MORE = >3 mois)
  - input[name=Resume] : CV file
  - input[name="Lettre de motivation"] : LDM file
  - input[type=checkbox] : CGU
  - button:has-text("Je postule")

Success signal : URL contains '?success=true#post-apply-success'
"""
import json


def build_js(url: str, profile: dict, cv_path: str, ldm_path: str = "") -> str:
    return (
        'async page => { '
        f'await page.goto({json.dumps(url)}, {{waitUntil:"domcontentloaded", timeout:30000}}); '
        'await page.waitForTimeout(5000); '
        # Civility Monsieur
        'await page.evaluate(() => { const r = document.getElementById("checkbox-2"); if (r) r.click(); }); '
        f'try {{ await page.fill("#lastName", {json.dumps(profile["lastname"])}); }} catch(e) {{}} '
        f'try {{ await page.fill("#firstName", {json.dumps(profile["firstname"])}); }} catch(e) {{}} '
        f'try {{ await page.fill("#email", {json.dumps(profile["email"])}); }} catch(e) {{}} '
        f'try {{ await page.fill("#phone", {json.dumps(profile["phone"])}); }} catch(e) {{}} '
        # Availability
        'try { await page.selectOption("select[name=availability]", "AVAILABILITY_MORE"); } catch(e) {} '
        # CV
        f'try {{ await page.setInputFiles("input[name=Resume]", {json.dumps(cv_path)}); }} catch(e) {{}} '
        'await page.waitForTimeout(1500); '
        # LDM (optional)
        + (f'try {{ await page.setInputFiles("input[name=\\"Lettre de motivation\\"]", {json.dumps(ldm_path)}); }} catch(e) {{}} ' if ldm_path else '')
        + 'await page.waitForTimeout(2000); '
        # CGU checkbox
        'await page.evaluate(() => { Array.from(document.querySelectorAll("input[type=checkbox]")).forEach(c => { if (c.offsetParent !== null && !c.checked) c.click(); }); }); '
        'await page.waitForTimeout(800); '
        # Submit
        'await page.locator("button[type=submit]:has-text(\\"Je postule\\")").last().click({timeout:5000}).catch(()=>{}); '
        'await page.waitForTimeout(8000); '
        'const finalUrl = page.url(); '
        'const success = /success=true.*post-apply-success/i.test(finalUrl); '
        'return {ok: success, finalUrl}; '
        '}'
    )
