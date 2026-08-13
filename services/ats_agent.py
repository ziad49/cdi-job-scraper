"""
ATS Agent — boîte à outils state-of-the-art (juin 2026) pour automatiser
les formulaires ATS modernes (Workday, AXA, SAP SuccessFactors, iCIMS, Phenom, etc.).

Techniques implémentées (cf. memory reference-ats-automation-2026) :
  1. react_fiber_bypass()      — Injection directe dans __reactProps$
  2. cdp_hardware_type()       — Frappe matérielle via Chrome DevTools Protocol
  3. submit_and_wait_api()     — Synchronisation réseau (page.expect_response)
  4. agent_fallback()          — Stagehand + Ollama Qwen2.5-Coder (LLM local)

Usage typique :
    from services.ats_agent import react_fiber_bypass, cdp_hardware_type, submit_and_wait_api

    # 1. Combo async (AXA Compétences, Workday skills)
    ok = await react_fiber_bypass(page, '#combo-skills', 'Python')

    # 2. Frappe avec debounce (Workday recherche skill)
    await cdp_hardware_type(page, search_input, 'Machine Learning')

    # 3. Soumission multi-step avec validation serveur
    data = await submit_and_wait_api(page, 'button[name="continuer"]', '/api/v1/validate')

    # 4. Champ inconnu/blocage → LLM fallback
    await agent_fallback(page, "Sélectionne 'France' dans le champ pays")
"""
from __future__ import annotations

import asyncio
import random
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from playwright.async_api import Page, ElementHandle

from services.utf8_integrity import record_form_check


ROOT = Path(__file__).resolve().parents[1]


class Utf8IntegrityError(RuntimeError):
    pass


def _record_utf8_evidence(target: str, expected: str, actual: str) -> None:
    state_path = ROOT / ".apply-state" / "session.json"
    try:
        state = json.loads(state_path.read_text(encoding="utf-8", errors="strict"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise Utf8IntegrityError("Active apply state missing for UTF-8 evidence") from exc
    record_form_check(
        agent=str(state.get("agent") or "solo"),
        page_id=str(state.get("page_id") or ""),
        label="ats-agent-text",
        target=target,
        expected=expected,
        actual=actual,
        state_dir=ROOT / ".apply-state",
    )


async def _fill_text_verified(locator, value: str) -> None:
    """Fill and require exact DOM equality for Unicode-bearing source text."""
    await locator.fill(value)
    actual = await locator.input_value()
    if actual != value:
        raise Utf8IntegrityError("UTF-8 integrity failure: DOM value differs from source")

    _record_utf8_evidence(str(locator), value, actual)


def _require_pre_submit_gate() -> None:
    gate = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "pre_submit_gate.py")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="strict",
        cwd=ROOT,
        env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
    )
    if gate.returncode != 0:
        raise RuntimeError(f"pre_submit_gate blocked: {gate.stderr.strip()}")


# ─── TECHNIQUE 1 : React Fiber Bypass ────────────────────────────────────────

REACT_BYPASS_JS = r"""
([selector, value, action]) => {
  const el = document.querySelector(selector);
  if (!el) return {ok: false, err: 'element_not_found'};

  // Trouver la clé __reactProps$xxxxx
  const propsKey = Object.keys(el).find(k => k.startsWith('__reactProps$'));
  if (!propsKey) return {ok: false, err: 'no_react_props'};

  const props = el[propsKey];

  // Trouver selectProps en walking la structure (réactive aux variations de version)
  function findSelectProps(obj, depth = 0) {
    if (!obj || depth > 6) return null;
    if (obj.selectProps) return obj.selectProps;
    if (obj.onChange && obj.options) return obj;  // structure simplifiée
    if (obj.children && obj.children.props) {
      const r = findSelectProps(obj.children.props, depth + 1);
      if (r) return r;
    }
    if (obj.props) {
      const r = findSelectProps(obj.props, depth + 1);
      if (r) return r;
    }
    return null;
  }

  const sp = findSelectProps(props);
  if (!sp) return {ok: false, err: 'no_select_props', debug: Object.keys(props)};

  try {
    // Action selon le besoin :
    if (action === 'open') {
      if (sp.onMenuOpen) sp.onMenuOpen();
      return {ok: true, action: 'menu_opened'};
    }
    if (action === 'input') {
      if (sp.onInputChange) sp.onInputChange(value, {action: 'input-change'});
      return {ok: true, action: 'input_set'};
    }
    if (action === 'select_value') {
      // Pour les combo avec une liste finie, on cherche l'option matchant value
      if (sp.options && sp.onChange) {
        const opt = sp.options.find(o =>
          (o.label || o.text || '').toLowerCase() === value.toLowerCase()
        ) || sp.options.find(o =>
          (o.label || o.text || '').toLowerCase().includes(value.toLowerCase())
        );
        if (opt) {
          sp.onChange(opt, {action: 'select-option'});
          return {ok: true, action: 'option_selected', label: opt.label || opt.text};
        }
        return {ok: false, err: 'option_not_in_static_list'};
      }
    }
    // Fallback : ouvre le menu + écrit value
    if (sp.onMenuOpen) sp.onMenuOpen();
    if (sp.onInputChange) sp.onInputChange(value, {action: 'input-change'});
    return {ok: true, action: 'menu_opened_and_input_set'};
  } catch (e) {
    return {ok: false, err: 'exception', msg: String(e).slice(0, 200)};
  }
}
"""


async def react_fiber_bypass(
    page: Page,
    dom_selector: str,
    value: str,
    action: str = "input",
) -> dict:
    """Injection directe dans React Fiber via __reactProps$, bypass DOM.

    Args:
        page: Playwright Page
        dom_selector: CSS selector du conteneur du combobox
        value: valeur à injecter / option à sélectionner
        action: 'open' | 'input' | 'select_value' | 'both' (par défaut input)

    Returns:
        {ok: bool, action: str, label?: str, err?: str}
    """
    return await page.evaluate(REACT_BYPASS_JS, [dom_selector, value, action])


# ─── TECHNIQUE 2 : CDP Hardware Events ────────────────────────────────────────

async def cdp_hardware_type(
    page: Page,
    element: ElementHandle | Any,
    text: str,
    delay_min: float = 0.05,
    delay_max: float = 0.15,
) -> None:
    """Frappe au clavier via Chrome DevTools Protocol — events `isTrusted: true`.

    Bypass : (1) debounce React, (2) anti-bot fingerprinting, (3) trace viewer logs.
    """
    if hasattr(element, "focus"):
        await element.focus()
    cdp = await page.context.new_cdp_session(page)
    try:
        for char in text:
            await cdp.send("Input.dispatchKeyEvent", {"type": "keyDown", "text": char})
            await asyncio.sleep(random.uniform(delay_min, delay_max))
            await cdp.send("Input.dispatchKeyEvent", {"type": "keyUp", "text": char})
    finally:
        await cdp.detach()
    if hasattr(element, "input_value"):
        actual = await element.input_value()
        if actual != text:
            raise Utf8IntegrityError("UTF-8 integrity failure after CDP typing")
        _record_utf8_evidence(str(element), text, actual)
    elif any(ord(char) > 127 for char in text):
        raise Utf8IntegrityError("Cannot read back Unicode value after CDP typing")


async def cdp_hardware_click(page: Page, x: float, y: float) -> None:
    """Clic souris au niveau OS via CDP — events `isTrusted: true`."""
    cdp = await page.context.new_cdp_session(page)
    try:
        await cdp.send("Input.dispatchMouseEvent", {
            "type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1
        })
        await asyncio.sleep(random.uniform(0.05, 0.12))
        await cdp.send("Input.dispatchMouseEvent", {
            "type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1
        })
    finally:
        await cdp.detach()


# ─── TECHNIQUE 3 : Synchronisation Réseau ────────────────────────────────────

async def submit_and_wait_api(
    page: Page,
    submit_selector: str,
    api_pattern: str,
    timeout_ms: int = 15000,
    accept_statuses: tuple[int, ...] = (200, 201, 204),
) -> dict:
    """Clique un bouton et attend la confirmation API du backend ATS.

    Barrière de synchronisation inviolable : remplace le polling DOM par
    une attente sur la réponse réseau réelle. Permet d'éviter "Target closed"
    et "stale element" après les transitions multi-step.

    Args:
        page: Playwright Page
        submit_selector: CSS selector du bouton à cliquer
        api_pattern: substring à matcher dans response.url
        timeout_ms: timeout de l'attente
        accept_statuses: codes HTTP considérés comme succès

    Returns:
        dict (JSON décodé de la réponse) ou raise

    Raises:
        ValueError: si le backend renvoie validationErrors / hasErrors
        TimeoutError: si pas de réponse dans timeout_ms
    """
    async with page.expect_response(
        lambda r: api_pattern in r.url and r.status in accept_statuses,
        timeout=timeout_ms,
    ) as info:
        await page.locator(submit_selector).click()
    response = await info.value
    try:
        data = await response.json()
    except Exception:
        return {"_raw_status": response.status, "_url": response.url}
    if isinstance(data, dict) and (data.get("validationErrors") or data.get("hasErrors") or data.get("errors")):
        raise ValueError(f"Backend rejet : {json.dumps(data, ensure_ascii=False)[:300]}")
    return data


# ─── TECHNIQUE 4 : LLM Fallback Local (Stagehand + Ollama) ───────────────────

async def agent_fallback(
    page: Page,
    task_description: str,
    *,
    model: str = "qwen2.5-coder:7b",  # déjà installé, rapide ; bascule vers 14b/32b si dispo
    ollama_url: str = "http://localhost:11434",
    timeout_s: int = 120,
) -> dict:
    """Délègue à un agent IA local (Ollama+Qwen2.5-Coder) la résolution d'un champ inconnu.

    Utilise browser-use sous le capot pour produire l'arbre d'accessibilité,
    raisonner et exécuter les actions Playwright.

    Args:
        page: Playwright Page connectée
        task_description: instruction en français pour l'agent
        model: nom du modèle Ollama
        ollama_url: URL du serveur Ollama
        timeout_s: timeout total

    Returns:
        {ok: bool, actions: list, result: ...}
    """
    try:
        from browser_use import Agent, Browser
        from langchain_ollama import ChatOllama
    except ImportError as e:
        return {"ok": False, "err": f"browser-use/langchain-ollama missing: {e}"}

    llm = ChatOllama(model=model, base_url=ollama_url, temperature=0.0, num_ctx=32000)
    browser = Browser(browser_context=page.context)
    agent = Agent(task=task_description, llm=llm, browser=browser, tool_call_in_content=False)
    try:
        result = await asyncio.wait_for(agent.run(), timeout=timeout_s)
        return {"ok": True, "result": result}
    except asyncio.TimeoutError:
        return {"ok": False, "err": "timeout"}
    except Exception as e:
        return {"ok": False, "err": f"agent_exception: {str(e)[:200]}"}


# ─── TECHNIQUE 5 : Select2 (jQuery) Injection ────────────────────────────────
# Pour AXA candidature-recrutement.axa.fr, SAP-classique, et autres ATS jQuery.

async def select2_add_option(
    page: Page,
    select_name: str,
    value: str,
    label: str,
) -> dict:
    """Ajoute une option à un multi-select Select2 sans clic, via jQuery direct.

    Bypass complet : pas de typing, pas de clic, pas de race condition.
    Crée l'<option>, l'ajoute au <select>, déclenche change event → Select2 se synchronise.

    Args:
        select_name: attribut name du <select> (ex: '18570[]')
        value: valeur numérique de l'option (ex: '12345')
        label: texte affiché

    Returns:
        {ok: bool, selected_count: int, err?: str}
    """
    return await page.evaluate("""([selName, val, lbl]) => {
      if (typeof jQuery === 'undefined' && typeof $ === 'undefined') return {ok:false, err:'no_jquery'};
      const $$ = (typeof jQuery !== 'undefined') ? jQuery : $;
      const $sel = $$(`select[name="${selName}"]`);
      if (!$sel.length) return {ok:false, err:'select_not_found'};
      const sel = $sel[0];

      // 1. Snapshot des options ACTUELLEMENT sélectionnées (label+value)
      const currentSelected = Array.from(sel.selectedOptions).map(o => ({value: o.value, text: o.text}));

      // 2. Vérif si la nouvelle option n'est pas déjà sélectionnée
      const alreadyIn = currentSelected.find(o => o.value === val || o.text === lbl);
      if (alreadyIn) {
        return {ok:true, selected_count: currentSelected.length, selected: currentSelected.map(o=>o.text), already:true};
      }

      // 3. Ajoute la nouvelle option à la liste
      const allItems = [...currentSelected, {value: val, text: lbl}];

      // 4. RECONSTRUIT entièrement le <select> avec TOUTES les options sélectionnées
      $sel.empty();
      allItems.forEach(item => {
        $sel.append(new Option(item.text, item.value, true, true));
      });

      // 5. Déclenche change pour que Select2 re-render ses tags
      $sel.trigger('change');

      const finalSelected = Array.from(sel.selectedOptions).map(o => o.text);
      return {ok:true, selected_count: finalSelected.length, selected: finalSelected};
    }""", [select_name, value, label])


async def select2_search_and_add(
    page: Page,
    search_input_id: str,
    select_name: str,
    query: str,
    pick_target: Optional[str] = None,
) -> dict:
    """Combo complète : type query → wait AJAX → ajoute la 1re option valide via jQuery.

    Différence avec smart_combobox_select : ici on PARSE la liste rendue
    par Select2 mais on AJOUTE via jQuery au lieu de cliquer (évite la perte d'état).
    """
    # 1. Focus + type via CDP (gardé pour respect du debounce et pour déclencher AJAX)
    search = page.locator(f'input[id="{search_input_id}"]')
    await search.scroll_into_view_if_needed()
    await search.click()
    await search.press('Control+A'); await search.press('Delete')
    el = await search.element_handle()
    if el:
        await cdp_hardware_type(page, el, query, delay_min=0.07, delay_max=0.13)
    await asyncio.sleep(2.8)

    # 2. Récupère options visibles dans le dropdown Select2
    candidates = await page.evaluate("""([sid]) => {
      const sb = document.querySelector(`input[id="${sid}"]`);
      if (!sb) return [];
      const rect = sb.getBoundingClientRect();
      const cands = [];
      // Select2 rend les options dans une <ul> dans le body
      document.querySelectorAll('.select2-results__option').forEach(el => {
        const r = el.getBoundingClientRect();
        if (!r.width || !r.height) return;
        if (r.top < rect.bottom - 5 || r.top > rect.bottom + 700) return;
        const t = (el.textContent||'').trim();
        if (!t || t.length > 80) return;
        if (t === 'Aucun résultat trouvé' || t === 'Recherche en cours…') return;
        // Récupère l'ID Select2 stocké dans le dataset
        const sid2 = el.getAttribute('id') || el.getAttribute('data-select2-id') || '';
        cands.push({t, id: sid2});
      });
      return cands;
    }""", [search_input_id])

    if not candidates:
        return {"ok": False, "err": "no_options_found", "query": query}

    # 3. Sélection cible
    chosen = None
    if pick_target:
        chosen = next((c for c in candidates if c["t"].lower() == pick_target.lower()), None)
        if not chosen:
            chosen = next((c for c in candidates if pick_target.lower() in c["t"].lower()), None)
    if not chosen:
        chosen = candidates[0]

    # 4. Récupère la VRAIE valeur via Select2 internal data
    real_val = await page.evaluate("""([itemId]) => {
      const li = document.getElementById(itemId);
      if (!li) return null;
      // Select2 stocke les data dans $.data
      if (typeof jQuery !== 'undefined' || typeof $ !== 'undefined') {
        const $$ = (typeof jQuery !== 'undefined') ? jQuery : $;
        const data = $$(li).data('data');
        if (data && data.id !== undefined) return String(data.id);
      }
      // Fallback : extraire un value-like
      return null;
    }""", [chosen["id"]])

    if not real_val:
        # Fallback: utiliser le texte comme valeur (souvent OK pour Select2 si l'option existe déjà côté serveur)
        real_val = chosen["t"]

    # 5. Ajoute via jQuery — plus de clic !
    return await select2_add_option(page, select_name, real_val, chosen["t"])


async def select2_collect_via_api(
    page: Page,
    search_input_id: str,
    query: str,
    api_pattern: str,
    pick_target: Optional[str] = None,
) -> Optional[dict]:
    """Pour les Select2 AJAX (AXA, etc.) : intercepte la réponse API serveur et extrait
    le vrai (id, name) au lieu de parser les <li> du DOM (qui n'ont que des IDs cosmétiques).

    Args:
        api_pattern: substring dans l'URL de l'API (ex: '_wizardPortalDatasetOptionsSearchApi')
        pick_target: label cible exact/fuzzy à matcher dans results[].name

    Returns: {id: str, label: str} ou None
    """
    search = page.locator(f'input[id="{search_input_id}"]')
    await search.scroll_into_view_if_needed()
    await search.click()
    await search.press('Control+A'); await search.press('Delete')
    await page.wait_for_timeout(300)

    # Setup wait BEFORE typing
    task = asyncio.create_task(
        page.wait_for_event('response', lambda r: api_pattern in r.url, timeout=15000)
    )
    # Type via CDP (debounce-safe)
    el = await search.element_handle()
    if el:
        await cdp_hardware_type(page, el, query, delay_min=0.08, delay_max=0.15)

    # Pour gérer le debounce : on collecte la DERNIÈRE réponse non-vide
    last_results = None
    deadline = asyncio.get_event_loop().time() + 6.0
    try:
        while asyncio.get_event_loop().time() < deadline:
            try:
                r = await asyncio.wait_for(task, timeout=2.0)
                body = await r.json()
                if body.get('results'):
                    last_results = body['results']
                # Re-arm for next response
                task = asyncio.create_task(
                    page.wait_for_event('response', lambda r: api_pattern in r.url, timeout=3000)
                )
            except (asyncio.TimeoutError, Exception):
                break
    except Exception:
        pass

    if not last_results:
        return None

    # Pick from results: exact match, then contains
    chosen = None
    if pick_target:
        chosen = next((x for x in last_results if x.get('name','').lower() == pick_target.lower()), None)
        if not chosen:
            chosen = next((x for x in last_results if pick_target.lower() in x.get('name','').lower()), None)
    if not chosen:
        chosen = last_results[0]
    return {"id": str(chosen.get('id')), "label": chosen.get('name', '')}


async def select2_collect_candidate(
    page: Page,
    search_input_id: str,
    query: str,
    pick_target: Optional[str] = None,
) -> Optional[dict]:
    """Tape une query dans le Select2, capture la 1re option valide (id+label) SANS l'ajouter.

    Utilisé pour précollecte avant select2_bulk_apply.
    Returns: {id, label} ou None
    """
    search = page.locator(f'input[id="{search_input_id}"]')
    await search.scroll_into_view_if_needed()
    await search.click()
    await search.press('Control+A'); await search.press('Delete')
    el = await search.element_handle()
    if el:
        await cdp_hardware_type(page, el, query, delay_min=0.07, delay_max=0.13)
    await asyncio.sleep(2.5)
    return await page.evaluate("""([sid, tgt]) => {
      const sb = document.querySelector(`input[id="${sid}"]`);
      if (!sb) return null;
      const rect = sb.getBoundingClientRect();
      const cands = [];
      document.querySelectorAll('.select2-results__option').forEach(el => {
        const r = el.getBoundingClientRect();
        if (!r.width || !r.height) return;
        if (r.top < rect.bottom - 5 || r.top > rect.bottom + 700) return;
        const t = (el.textContent||'').trim();
        if (!t || t.length > 80) return;
        if (t === 'Aucun résultat trouvé' || t.includes('Recherche en cours')) return;
        const $$ = window.jQuery || window.$;
        const data = $$ ? $$(el).data('data') : null;
        cands.push({id: data ? String(data.id) : el.id, text: t});
      });
      if (!cands.length) return null;
      if (tgt) {
        const exact = cands.find(c => c.text.toLowerCase() === tgt.toLowerCase());
        if (exact) return {id: exact.id, label: exact.text};
        const contains = cands.find(c => c.text.toLowerCase().includes(tgt.toLowerCase()));
        if (contains) return {id: contains.id, label: contains.text};
      }
      return {id: cands[0].id, label: cands[0].text};
    }""", [search_input_id, pick_target or ""])


async def select2_bulk_apply(
    page: Page,
    select_name: str,
    items: list[dict],
) -> dict:
    """Applique en BULK une liste de (id, label) sur un Select2.

    Args:
        items: liste de {id: str, label: str}

    Returns: {ok, selected_count, selected}
    """
    return await page.evaluate("""([selName, items]) => {
      const $$ = window.jQuery || window.$;
      if (!$$) return {ok:false, err:'no_jquery'};
      const $sel = $$(`select[name="${selName}"]`);
      if (!$sel.length) return {ok:false, err:'select_not_found'};
      const sel = $sel[0];
      // Vider et reconstruire avec TOUS les items demandés
      $sel.empty();
      items.forEach(it => $sel.append(new Option(it.label, it.id, true, true)));
      $sel.trigger('change');
      const finalSelected = Array.from(sel.selectedOptions).map(o => o.text);
      return {ok:true, selected_count: finalSelected.length, selected: finalSelected};
    }""", [select_name, items])


# ─── HELPERS COMBINÉS ────────────────────────────────────────────────────────

async def smart_combobox_select(
    page: Page,
    container_selector: str,
    search_input_id: str,
    query: str,
    target_label: Optional[str] = None,
) -> dict:
    """Sélection de combo async avec cascade : Fiber bypass → CDP type+click.

    Stratégie :
      1. Essai Fiber bypass (instantané, déterministe)
      2. Fallback CDP : focus search, frappe matérielle, attente, clic option
    """
    # Tentative 1 : Fiber bypass
    res = await react_fiber_bypass(page, container_selector, target_label or query, action="select_value")
    if res.get("ok"):
        return {"strategy": "fiber", "result": res}

    # Tentative 2 : ouvrir menu via Fiber + CDP type
    await react_fiber_bypass(page, container_selector, query, action="open")
    search_input = page.locator(f'input[id="{search_input_id}"]')
    el = await search_input.element_handle()
    if el:
        await cdp_hardware_type(page, el, query)
        await asyncio.sleep(2.5)  # debounce + API response

    # Clic option via CDP au lieu de .click() JS
    info = await page.evaluate("""([sid, tgt]) => {
      const sb = document.querySelector(`input[id="${sid}"]`);
      if (!sb) return null;
      const rect = sb.getBoundingClientRect();
      const cands = [];
      document.querySelectorAll('li, [role=option]').forEach(el => {
        const r = el.getBoundingClientRect();
        if (!r.width || !r.height) return;
        if (r.top < rect.bottom - 5 || r.top > rect.bottom + 700) return;
        const t = (el.textContent||'').trim();
        if (!t || t.length > 80) return;
        if (['Accueil','Connexion'].includes(t)) return;
        if (t.includes('Recherche en cours') || t.includes('Aucun résultat')) return;
        cands.push({t, x: r.left + r.width/2, y: r.top + r.height/2});
      });
      if (!cands.length) return null;
      let chosen = tgt ? cands.find(c => c.t.toLowerCase() === tgt.toLowerCase()) : null;
      if (!chosen && tgt) chosen = cands.find(c => c.t.toLowerCase().includes(tgt.toLowerCase()));
      if (!chosen) chosen = cands[0];
      return chosen;
    }""", [search_input_id, target_label or ""])

    if not info:
        return {"strategy": "failed", "result": "no_options"}

    # Click via CDP au coordinate exact
    await cdp_hardware_click(page, info["x"], info["y"])
    return {"strategy": "cdp_click", "result": info["t"]}


# ─── DIAGNOSTIC TOOLS ────────────────────────────────────────────────────────

async def probe_react_props(page: Page, dom_selector: str) -> dict:
    """Probe la structure __reactProps$ d'un élément pour debug / RE."""
    return await page.evaluate("""(sel) => {
      const el = document.querySelector(sel);
      if (!el) return {err: 'not_found'};
      const keys = Object.keys(el);
      const propsKey = keys.find(k => k.startsWith('__reactProps$'));
      const fiberKey = keys.find(k => k.startsWith('__reactFiber$'));
      if (!propsKey) return {keys: keys.slice(0,10), err: 'no_react_props'};
      const props = el[propsKey];
      function summarize(obj, depth = 0) {
        if (!obj || depth > 5) return null;
        if (typeof obj === 'function') return 'fn';
        if (Array.isArray(obj)) return 'array['+obj.length+']';
        if (typeof obj !== 'object') return String(obj).slice(0,60);
        const out = {};
        for (const k of Object.keys(obj).slice(0,20)) {
          out[k] = typeof obj[k] === 'function' ? 'fn' :
                   typeof obj[k] === 'object' ? summarize(obj[k], depth+1) :
                   String(obj[k]).slice(0,60);
        }
        return out;
      }
      return {hasProps: true, hasFiber: !!fiberKey, structure: summarize(props)};
    }""", dom_selector)


# ─────────────────────────────────────────────────────────────────────────────
# Workday helpers (validated 2026-06-04 on Abeille Assurances wd103)
# ─────────────────────────────────────────────────────────────────────────────


async def workday_click_overlay(page, aria_label: str, timeout_ms: int = 10000) -> bool:
    """Click Workday submit-style button via the overlay div[role=button].

    Workday wraps actual <button data-automation-id=...> with an invisible
    <div data-automation-id="click_filter" role="button" aria-label="...">
    that intercepts pointer events. Native Playwright clicks time-out — clicking
    the overlay (matched by aria-label) is the canonical bypass.
    """
    try:
        await page.locator(f'div[role="button"][aria-label="{aria_label}"]').first.click(timeout=timeout_ms)
        return True
    except Exception:
        try:
            await page.locator(f'button[aria-label="{aria_label}"]').first.click(timeout=timeout_ms, force=True)
            return True
        except Exception:
            return False


async def workday_submit_step(page, timeout_ms: int = 10000) -> bool:
    """Click Workday pageFooterNextButton with force=True (between steps)."""
    try:
        await page.locator('[data-automation-id="pageFooterNextButton"]').first.click(timeout=timeout_ms, force=True)
        return True
    except Exception:
        return False


async def workday_create_account(page, email: str, password: str) -> str:
    """Fill Workday 'Créer un compte' form + click submit overlay."""
    await _fill_text_verified(page.locator('[data-automation-id="email"]').first, email)
    await _fill_text_verified(page.locator('[data-automation-id="password"]').first, password)
    await _fill_text_verified(page.locator('[data-automation-id="verifyPassword"]').first, password)
    cb = page.locator('[data-automation-id="createAccountCheckbox"]').first
    if not await cb.is_checked():
        await cb.check()
    await page.wait_for_timeout(500)
    ok = await workday_click_overlay(page, 'Créer un compte', timeout_ms=12000)
    return 'submitted' if ok else 'no_button'


async def workday_login(page, email: str, password: str) -> str:
    """Fill Workday login form + click Connexion overlay."""
    await _fill_text_verified(page.locator('[data-automation-id="email"]').first, email)
    await _fill_text_verified(page.locator('[data-automation-id="password"]').first, password)
    await page.wait_for_timeout(500)
    ok = await workday_click_overlay(page, 'Connexion', timeout_ms=12000)
    return 'submitted' if ok else 'no_button'


# ─────────────────────────────────────────────────────────────────────────────
# Aplitrak / Lumesse / recruitmentplatform.com helpers
# (validated 2026-06-04 on La Banque Postale)
# ─────────────────────────────────────────────────────────────────────────────


APLITRAK_STANDARD_FIELDS = {
    'first_name_2': 'Prénom',
    'last_name_3': 'Nom',
    'e-mail_address_4': 'you@example.com',
    'phone-number_phone__home__5': '600000000',
}


async def aplitrak_fill_personal(page, profile=None) -> None:
    """Fill standard Aplitrak personal-info inputs (best-effort)."""
    data = {**APLITRAK_STANDARD_FIELDS, **(profile or {})}
    for sel, val in data.items():
        try:
            await _fill_text_verified(page.locator(f'#{sel}'), val)
        except Utf8IntegrityError:
            raise
        except Exception:
            pass
    try:
        await page.select_option('#form_of_address_1', label='M.')
    except Exception:
        pass


async def aplitrak_fill_custom_questions(page,
                                          niveau_label: str = 'Bac+5 (Master 2)',
                                          duree_pattern: str = '12',
                                          rythme: str = '3 semaines entreprise / 1 semaine école',
                                          date_iso: str = '2026-09-01') -> None:
    """Auto-fill per-tenant custom_question_* selects + date input.

    Auto-detects which selects offer 'Contrat d'apprentissage' / 'Bac+5'
    so it works even if the numeric IDs differ.
    """
    selects = await page.evaluate(
        "() => Array.from(document.querySelectorAll('select'))"
        ".filter(s => s.offsetWidth > 0)"
        ".map(s => ({id: s.id, opts: Array.from(s.options).map(o => o.text)}))"
    )
    for s in selects:
        sid = s['id']
        if sid in ('form_of_address_1', 'dps_dps_17', 'country-code_phone__home__5'):
            continue
        opts = s['opts']
        if "Contrat d'apprentissage" in opts:
            try: await page.select_option(f'#{sid}', label="Contrat d'apprentissage")
            except Exception: pass
        for o in opts:
            if ('Bac+5' in o or 'Master 2' in o):
                try:
                    await page.select_option(f'#{sid}', label=o)
                    break
                except Exception: pass

    await page.evaluate(
        "(pattern) => {"
        "  const rs = document.querySelectorAll('input[type=\"radio\"]');"
        "  const re = new RegExp(pattern + '.?mois|' + pattern + '_mois', 'i');"
        "  for (const r of rs) {"
        "    const v = (r.value||'') + (r.id||'');"
        "    if (re.test(v) && !r.checked) { r.click(); return; }"
        "  }"
        "}",
        duree_pattern,
    )

    try: await _fill_text_verified(page.locator('#custom_question_480_12'), rythme)
    except Utf8IntegrityError: raise
    except Exception: pass

    await page.evaluate(
        "(date) => {"
        "  const el = document.getElementById('custom_question_483_13') || document.querySelector('input[type=\"date\"]');"
        "  if (el) {"
        "    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;"
        "    setter.call(el, date);"
        "    el.dispatchEvent(new Event('input', {bubbles: true}));"
        "    el.dispatchEvent(new Event('change', {bubbles: true}));"
        "  }"
        "}",
        date_iso,
    )


async def aplitrak_upload_cv(page, cv_path: str) -> bool:
    """Reveal Aplitrak's hidden file input + upload CV."""
    await page.evaluate("() => { const b = document.getElementById('upload_btn_attached_resume_14'); if (b) b.click(); }")
    await page.wait_for_timeout(1500)
    try:
        await page.set_input_files('input[type="file"]', cv_path)
        await page.wait_for_timeout(3000)
        return True
    except Exception:
        return False


async def aplitrak_submit(page) -> str:
    """Click 'Envoyer' button — returns 'OK', 'ERRORS:<list>', 'UNKNOWN:<body>'."""
    _require_pre_submit_gate()
    await page.evaluate(
        "() => {"
        "  const sb = Array.from(document.querySelectorAll('input[type=submit], button[type=submit]'))"
        "    .find(b => /Envoyer|Submit/i.test((b.value||'') + (b.textContent||'')));"
        "  if (sb) sb.click();"
        "}"
    )
    await page.wait_for_timeout(9000)
    text = await page.evaluate("() => (document.body.innerText||'').slice(0,400)")
    if 'Merci' in text or 'reçu' in text or 'bien re' in text:
        return 'OK'
    errs = await page.evaluate(
        "() => Array.from(document.querySelectorAll('.has-error, [role=alert]'))"
        ".filter(el => el.offsetWidth > 0)"
        ".map(el => (el.textContent||'').trim().slice(0, 80))"
        ".filter(t => t).slice(0, 5)"
    )
    return f'ERRORS:{errs}' if errs else f'UNKNOWN:{text[:120]}'


# ─────────────────────────────────────────────────────────────────────────────
# Phenom (Workday wrapper on careers.*.com — Thales/Allianz/SG/Ofi)
# Validated 2026-06-04 on careers.thalesgroup.com
# ─────────────────────────────────────────────────────────────────────────────


PHENOM_REGION_DEPT_BY_POSTAL = {
    '66': 'Pyrénées-Orientales',
    '75': 'Paris',
    '92': 'Hauts-de-Seine',
    '78': 'Yvelines',
    '93': 'Seine-Saint-Denis',
    '94': 'Val-de-Marne',
    '95': "Val-d'Oise",
    '69': 'Rhône',
    '13': 'Bouches-du-Rhône',
    '06': 'Alpes-Maritimes',
    '49': 'Maine-et-Loire',
    '44': 'Loire-Atlantique',
    '67': 'Bas-Rhin',
    '33': 'Gironde',
    '31': 'Haute-Garonne',
    '59': 'Nord',
    '62': 'Pas-de-Calais',
}


async def phenom_upload_cv_autofill(page, cv_path: str) -> bool:
    """Upload CV via first input[type=file] + wait 8s for autofill cascade."""
    try:
        await page.set_input_files('input[type="file"]', cv_path)
        await page.wait_for_timeout(8000)
        return True
    except Exception:
        return False


async def phenom_fill_step1_remaining(page,
                                       source_type: str = 'Job Board',
                                       source_sub: str = 'Welcome to the jungle',
                                       device_type: str = 'Mobile',
                                       postal_code: str = '75001') -> None:
    """Fill the Phenom step-1 fields the CV-autofill doesn't populate."""
    await page.select_option('#sourceType', label=source_type)
    await page.wait_for_timeout(2500)
    try: await page.select_option('#applicantSource', label=source_sub)
    except Exception: pass
    try: await page.select_option('#deviceType', label=device_type)
    except Exception: pass

    region = PHENOM_REGION_DEPT_BY_POSTAL.get(postal_code[:2])
    if region:
        try:
            await page.select_option(r'#cntryFields\.regionReference', label=region)
        except Exception: pass

    await page.evaluate(
        "() => {"
        "  const cb = document.getElementById('privacyCheckBox');"
        "  if (cb && !cb.checked) cb.click();"
        "}"
    )


async def phenom_submit_next(page) -> bool:
    try:
        await page.locator('button#next').first.click(timeout=10000)
        return True
    except Exception:
        return False


async def phenom_submit_final(page) -> bool:
    """Click 'Soumettre' button on Phenom review step."""
    _require_pre_submit_gate()
    clicked = await page.evaluate(
        "() => {"
        "  const els = Array.from(document.querySelectorAll('button'))"
        "    .filter(b => b.offsetWidth>0 && /^Soumettre$/.test((b.textContent||'').trim()));"
        "  if (els.length) { els[0].click(); return true; }"
        "  return false;"
        "}"
    )
    return bool(clicked)


# ─────────────────────────────────────────────────────────────────────────────
# LBA (labonnealternance.apprentissage.beta.gouv.fr) helpers
# Validated 2026-06-04 on Atlas Copco Applications Industrielles
# ─────────────────────────────────────────────────────────────────────────────


async def lba_open_modal(page) -> bool:
    """Click LBA 'Candidature simplifiée' button to open the modal."""
    try:
        btn = page.locator('button:has-text("Candidature simplifiée")').first
        await btn.scroll_into_view_if_needed()
        await btn.click()
        await page.wait_for_timeout(2000)
        # Verify modal opened
        return await page.evaluate("() => !!document.querySelector('[role=dialog]')")
    except Exception:
        return False


async def lba_fill_personal(page, profile=None) -> None:
    """Fill LBA modal personal info fields. Defaults to Prénom's identity."""
    data = {
        'applicant_first_name': 'Prénom',
        'applicant_last_name': 'Nom',
        'applicant_email': 'you@example.com',
        'applicant_phone': '0600000000',
        **(profile or {}),
    }
    for sel, val in data.items():
        try:
            await _fill_text_verified(page.locator(f'#{sel}'), val)
        except Utf8IntegrityError:
            raise
        except Exception:
            pass
    # Radio "déjà inscrit en formation" (idx 0)
    await page.evaluate("""() => {
      const r = document.querySelector('input[name="applicant_inscription_formation"]');
      if (r && !r.checked) r.click();
    }""")


async def lba_fill_alternance(page, duree_label='12 mois',
                                formation_desc="Cinquième année à l'Votre École, spécialité Intelligence Artificielle (rentrée octobre 2026)",
                                rythm='3 semaines entreprise / 1 semaine école',
                                ldm: str = '') -> None:
    """Fill alternance-specific LBA modal fields.

    The `select-_r_XX_` IDs are dynamic per session — find them by their
    label text instead.
    """
    # Find durée select by label
    durée_id = await page.evaluate("""() => {
      const labels = Array.from(document.querySelectorAll('label')).filter(l => /Dur[ée]e du contrat/i.test(l.textContent||''));
      return labels.length ? labels[0].getAttribute('for') : null;
    }""")
    if durée_id:
        try:
            await page.select_option(f'#{durée_id}', label=duree_label)
        except Exception:
            pass

    try: await _fill_text_verified(page.locator('#applicant_formation_description'), formation_desc)
    except Utf8IntegrityError: raise
    except Exception: pass
    try: await _fill_text_verified(page.locator('#applicant_rythm_description'), rythm)
    except Utf8IntegrityError: raise
    except Exception: pass
    if ldm:
        try: await _fill_text_verified(page.locator('#applicant_message'), ldm)
        except Utf8IntegrityError: raise
        except Exception: pass


async def lba_upload_cv(page, cv_path: str) -> bool:
    """Upload CV to LBA modal."""
    try:
        await page.set_input_files('input[type="file"]', cv_path)
        await page.wait_for_timeout(2000)
        return True
    except Exception:
        return False


async def lba_submit(page) -> str:
    """Click 'J'envoie ma candidature'. Returns 'OK' / 'ALREADY' / 'UNKNOWN'."""
    _require_pre_submit_gate()
    await page.evaluate("""() => {
      const b = Array.from(document.querySelectorAll('button')).find(el => el.offsetWidth>0 && /envoie ma candidature|envoyer/i.test((el.textContent||'')));
      if (b) b.click();
    }""")
    await page.wait_for_timeout(8000)
    text = await page.evaluate("() => (document.body.innerText||'').slice(0,600)")
    if 'Bravo' in text and 'postul' in text:
        return 'OK'
    if 'déjà postul' in text.lower():
        return 'ALREADY'
    return f'UNKNOWN:{text[:80]}'
