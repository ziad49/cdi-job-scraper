"""
Compteur en TEMPS RÉEL des candidatures, synchronisé avec Notion.

Affiche 3 chiffres qui s'auto-rafraîchissent (8 s) :
  - ENVOYÉES (toutes) = Postulée + Entretien + Refusée
  - ENTRETIEN / réponse positive
  - REFUSÉES

Lancer :
    .venv/bin/python scripts/counter_server.py        # port 8765
    # puis ouvrir http://localhost:8765
"""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
KEY = os.environ["NOTION_API_KEY"]
DB = os.environ["NOTION_DATABASE_ID"]
PORT = int(os.environ.get("COUNTER_PORT", "8765"))
H = {"Authorization": f"Bearer {KEY}", "Notion-Version": "2022-06-28",
     "Content-Type": "application/json"}

# statuts qui comptent comme "candidature envoyée"
ENVOYE_STATUTS = ("Postulée", "Entretien", "Refusée")


def fetch_status(statut):
    out, cursor = [], None
    while True:
        body = {"filter": {"property": "Statut", "select": {"equals": statut}},
                "page_size": 100}
        if cursor:
            body["start_cursor"] = cursor
        r = requests.post(f"https://api.notion.com/v1/databases/{DB}/query",
                          headers=H, json=body, timeout=20)
        r.raise_for_status()
        data = r.json()
        for p in data["results"]:
            pr = p["properties"]
            ent = "".join(t["plain_text"] for t in pr.get("Entreprise ", pr.get("Entreprise", {})).get("title", []))
            poste = "".join(t["plain_text"] for t in pr.get("Poste", {}).get("rich_text", []))
            date = (pr.get("Date", {}).get("date") or {}).get("start") or ""
            link = pr.get("Link", {}).get("url") or ""
            out.append({"entreprise": ent, "poste": poste, "date": date,
                        "link": link, "created": p.get("created_time", "")})
        if not data.get("has_more"):
            break
        cursor = data["next_cursor"]
    return out


def fetch_all():
    postulee = fetch_status("Postulée")
    entretien = fetch_status("Entretien")
    refusee = fetch_status("Refusée")
    refus_entretien = fetch_status("Refusé après entretien")
    a_postuler = fetch_status("À postuler")
    # tri du plus récent en haut (date de publication, sinon date de création Notion)
    a_postuler.sort(key=lambda x: (x.get("date") or x.get("created") or ""),
                    reverse=True)
    envoye = len(postulee) + len(entretien) + len(refusee) + len(refus_entretien)
    return {
        "envoye": envoye,
        "entretien": len(entretien),
        "refuse": len(refusee),
        "refus_entretien": len(refus_entretien),
        "a_remplir": len(a_postuler),  # à remplir à la main (statut "À postuler")
        "items": (postulee + entretien),  # liste des "en cours" + entretiens
        "items_entretien": entretien,
        "items_refus": refusee,
        "items_a_remplir": a_postuler,
    }


PAGE = """<!doctype html><html lang=fr><head><meta charset=utf-8>
<title>Candidatures - tableau de bord</title>
<style>
 body{margin:0;font-family:-apple-system,Segoe UI,Roboto,sans-serif;
   background:#0f1226;color:#fff;display:flex;flex-direction:column;
   align-items:center;min-height:100vh;padding:30px 12px}
 .title{font-size:18px;letter-spacing:3px;text-transform:uppercase;color:#8aa0ff;opacity:.85;margin-bottom:24px}
 .title .dot{display:inline-block;width:8px;height:8px;border-radius:50%;
   background:#41d18a;margin-right:8px;animation:pulse 1.6s infinite}
 .cards{display:flex;gap:20px;flex-wrap:wrap;justify-content:center}
 .card{background:#1a1f3d;border-radius:18px;padding:26px 34px;min-width:200px;text-align:center;
   box-shadow:0 6px 24px rgba(0,0,0,.3)}
 .card .lab{font-size:13px;letter-spacing:2px;text-transform:uppercase;color:#aab;margin-bottom:8px}
 .card .num{font-size:96px;font-weight:800;line-height:1;transition:transform .3s}
 .card .num.bump{transform:scale(1.15)}
 .sent .num{background:linear-gradient(90deg,#5b8cff,#9b6bff);-webkit-background-clip:text;-webkit-text-fill-color:transparent}
 .itw .num{color:#41d18a}
 .ref .num{color:#ff6b81}
 .rae .num{color:#c46bff}
 .rae{border:1px solid #c46bff33}
 .todo .num{color:#ffb454}
 .todo{border:1px solid #ffb45433}
 .sub{color:#8a93b5;font-size:13px;margin-top:18px}
 .listhead{margin:30px 0 10px;color:#ffb454;font-size:14px;letter-spacing:1px;
   text-transform:uppercase;font-weight:700}
 ul{list-style:none;padding:0;margin:0;max-width:760px;width:100%}
 li{background:#161a33;margin:6px;padding:9px 14px;border-radius:10px;
   display:flex;align-items:center;gap:12px;font-size:13px}
 li .d{color:#ffb454;font-variant-numeric:tabular-nums;white-space:nowrap;
   font-size:12px;min-width:78px}
 li .e{font-weight:600;min-width:150px}
 li a.e{color:#cdd6ff;text-decoration:none}
 li a.e:hover{text-decoration:underline}
 li .p{color:#9aa3c7;flex:1;text-align:right}
 @keyframes pulse{0%,100%{opacity:1}50%{opacity:.3}}
</style></head><body>
 <div class=title><span class=dot></span>Tableau de bord candidatures alternance</div>
 <div class=cards>
   <div class="card sent"><div class=lab>Envoyées (total)</div><div class=num id=envoye>—</div></div>
   <div class="card itw"><div class=lab>Entretien / positif</div><div class=num id=entretien>—</div></div>
   <div class="card ref"><div class=lab>Refusées</div><div class=num id=refuse>—</div></div>
   <div class="card rae"><div class=lab>Refus après entretien</div><div class=num id=refusentretien>—</div></div>
   <div class="card todo"><div class=lab>À remplir à la main</div><div class=num id=aremplir>—</div></div>
 </div>
 <div class=sub id=s>synchronisé en direct avec Notion</div>
 <div class=listhead>📋 À remplir à la main <span id=remplircount></span> · du plus récent en haut</div>
 <ul id=list></ul>
<script>
let prev={};
function setNum(id,val){const el=document.getElementById(id);
  if(prev[id]!==undefined&&val!==prev[id]){el.classList.add('bump');setTimeout(()=>el.classList.remove('bump'),300);}
  prev[id]=val;el.textContent=val;}
async function tick(){
 try{const r=await fetch('/count');const d=await r.json();
  setNum('envoye',d.envoye);setNum('entretien',d.entretien);setNum('refuse',d.refuse);setNum('refusentretien',d.refus_entretien);setNum('aremplir',d.a_remplir);
  document.getElementById('s').textContent='synchronisé '+new Date().toLocaleTimeString('fr-FR')+' avec Notion';
  document.getElementById('remplircount').textContent='('+d.a_remplir+')';
  const fmt=s=>{if(!s)return '—';const m=s.slice(0,10).split('-');return m.length===3?`${m[2]}/${m[1]}/${m[0]}`:s.slice(0,10);};
  document.getElementById('list').innerHTML=(d.items_a_remplir||[]).map(i=>{
   const ent=i.link?`<a class=e href="${i.link}" target=_blank>${i.entreprise||'?'}</a>`:`<span class=e>${i.entreprise||'?'}</span>`;
   return `<li><span class=d>${fmt(i.date)}</span>${ent}<span class=p>${i.poste||''}</span></li>`;}).join('');
 }catch(e){document.getElementById('s').textContent='erreur de synchro, nouvelle tentative…';}
}
tick();setInterval(tick,8000);
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.startswith("/count"):
            try:
                payload = fetch_all()
                body = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
            except Exception as e:
                body = json.dumps({"envoye": "?", "entretien": "?", "refuse": "?",
                                   "items": [], "error": str(e)}).encode()
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            body = PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)


if __name__ == "__main__":
    print(f"Tableau de bord → http://localhost:{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
