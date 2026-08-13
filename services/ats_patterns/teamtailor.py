"""Teamtailor ATS pattern — careers.<company>.com (teamtailor backend).

Form structure:
  - #candidate_first_name
  - #candidate_last_name
  - #candidate_email
  - #candidate_phone
  - #candidate_resume_remote_url (file)
  - #candidate_file_remote_url (additional file, optional)
  - #candidate_job_applications_attributes_0_cover_letter (textarea)
  - #candidate_consent_given (checkbox)
  - button[name=commit] (submit)

Success signal : URL contains '/applications/.../thanks' OR text "thanks for applying"
"""
import json


def build_js(url: str, profile: dict, cv_path: str, ldm_text: str = "") -> str:
    return (
        'async page => { '
        f'await page.goto({json.dumps(url)}, {{waitUntil:"domcontentloaded", timeout:30000}}); '
        'await page.waitForTimeout(4500); '
        # Click apply if not on form
        'const onForm = !!document.querySelector("#candidate_first_name"); '
        'if (!onForm) { '
        '  await page.evaluate(() => { const a = Array.from(document.querySelectorAll("a, button")).find(b => /apply for this job|apply|postul/i.test((b.innerText||""))); if (a) a.click(); }); '
        '  await page.waitForTimeout(4500); '
        '} '
        f'try {{ await page.fill("#candidate_first_name", {json.dumps(profile["firstname"])}); }} catch(e) {{}} '
        f'try {{ await page.fill("#candidate_last_name", {json.dumps(profile["lastname"])}); }} catch(e) {{}} '
        f'try {{ await page.fill("#candidate_email", {json.dumps(profile["email"])}); }} catch(e) {{}} '
        f'try {{ await page.fill("#candidate_phone", {json.dumps(profile["phone"])}); }} catch(e) {{}} '
        f'try {{ await page.setInputFiles("#candidate_resume_remote_url", {json.dumps(cv_path)}); }} catch(e) {{}} '
        'await page.waitForTimeout(3000); '
        f'try {{ await page.fill("#candidate_job_applications_attributes_0_cover_letter", {json.dumps(ldm_text[:1500])}); }} catch(e) {{}} '
        'try { await page.locator("#candidate_consent_given").check({force:true}); } catch(e) {} '
        'await page.locator("button[name=commit], input[name=commit]").first().click({timeout:5000}).catch(()=>{}); '
        'await page.waitForTimeout(8000); '
        'const finalUrl = page.url(); '
        'const body = await page.evaluate(() => document.body.innerText.slice(0,2500)); '
        'const success = /thanks for applying|thanks|application.*received|merci/i.test(body) || /\\/thanks\\//i.test(finalUrl); '
        'return {ok: success, finalUrl}; '
        '}'
    )
