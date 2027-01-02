"""Liiga (liiga.fi) : points, buts, passes -> site/liiga.json"""
import json, math, os, time, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone

API = "https://liiga.fi/api/v2"
cache = {}

def get(url):
    if url not in cache:
        for essai in range(3):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    cache[url] = json.load(r)
                break
            except Exception:
                if essai == 2:
                    print("Adresse en échec :", url)
                    raise
                time.sleep(3)
    return cache[url]

def publie(nom):
    """Fichier déjà en ligne, ou None s'il n'existe pas encore."""
    depot = os.environ.get("GITHUB_REPOSITORY")
    if not depot:
        return None
    qui, quoi = depot.split("/")
    try:
        return get(f"https://{qui}.github.io/{quoi}/{nom}?t={int(time.time())}")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise

MARCHES = ("point", "but", "passe")

def camp(m, cote):
    t = m[cote]
    return str(t["teamId"]).split(":")[0], t

def feuille(m):
    """{équipe: [joueurs alignés avec buts et passes]} pour un match."""
    d = get(f"{API}/games/{m['season']}/{m['id']}")
    if "homeTeamPlayers" not in d:
        raise ValueError(f"Format inattendu, champs reçus : {list(d)}")
    res = {}
    for cote in ("homeTeam", "awayTeam"):
        equipe, t = camp(m, cote)
        buts = t.get("goalEvents") or []
        lignes = []
        for p in d.get(cote + "Players") or []:
            role = str(p.get("roleCode") or p.get("role") or "").upper()
            if role in ("MV", "GOALIE", "GOALKEEPER") or p.get("line") in (None, 0):
                continue
            pid = p["id"]
            b = sum(e.get("scorerPlayerId") == pid for e in buts)
            a = sum(pid in (e.get("assistantPlayerIds") or []) for e in buts)
            lignes.append({"id": pid, "nom": f"{p['firstName']} {p['lastName']}",
                           "photo": p.get("pictureUrl") or "", "but": b, "passe": a, "point": b + a})
        res[equipe] = lignes
    return res

def nom_equipe(t):
    return t.get("teamName") or str(t["teamId"]).split(":")[-1].upper()

def combine(choix, taille, exclus=()):
    res = []
    for c in choix:
        if c not in exclus and len(res) < taille and c["match"] not in [r["match"] for r in res]:
            res.append(c)
    return res if len(res) == taille else []

def calculer():
    auj = datetime.now(timezone.utc)
    saison = auj.year + (auj.month >= 7)
    tous = get(f"{API}/games?tournament=runkosarja&season={saison}")
    if not isinstance(tous, list) or not tous or "homeTeam" not in tous[0]:
        raise ValueError("Calendrier au format inattendu : " + str(tous)[:200])
    tous.sort(key=lambda m: m["start"])
    finis = [m for m in tous if m.get("ended")]
    avenir = [m for m in tous if not m.get("ended") and m["start"][:10] >= f"{auj:%Y-%m-%d}"]
    jour = avenir[0]["start"][:10] if avenir else None
    matchs = [m for m in avenir if m["start"][:10] == jour]

    equipes = {}
    for m in matchs:
        for cote in ("homeTeam", "awayTeam"):
            eq, t = camp(m, cote)
            passes = [x for x in finis if eq in (camp(x, "homeTeam")[0], camp(x, "awayTeam")[0])][-12:]
            joueurs, encaisses = {}, []
            for x in reversed(passes):
                adv = "awayTeam" if camp(x, "homeTeam")[0] == eq else "homeTeam"
                encaisses.append(x[adv].get("goals") or 0)
                for j in feuille(x).get(eq, []):
                    joueurs.setdefault(j["id"], []).append(j)
            logos = t.get("logos") or {}
            equipes[eq] = {"nom": nom_equipe(t), "joueurs": joueurs,
                           "logo": logos.get("lightBg") or logos.get("darkBg") or "",
                           "enc": sum(encaisses) / len(encaisses) if encaisses else None}
    valides = [e["enc"] for e in equipes.values() if e["enc"]]
    moyenne = sum(valides) / len(valides) if valides else 1

    liste, options = [], []
    for m in matchs:
        aligne = {j["id"] for l in feuille(m).values() for j in l}
        for cote, autre, lieu in (("homeTeam", "awayTeam", 1.05), ("awayTeam", "homeTeam", 0.95)):
            eq, adv = camp(m, cote)[0], camp(m, autre)[0]
            f = (equipes[adv]["enc"] or moyenne) / moyenne * lieu
            for pid, jeux in equipes[eq]["joueurs"].items():
                n = len(jeux)
                if n < 5 or (aligne and pid not in aligne):
                    continue
                probas = {k: round(100 * (1 - math.exp(-sum(x[k] for x in jeux) / n * f)), 1) for k in MARCHES}
                base = {"match": m["id"], "saison": saison, "debut": m["start"], "id": pid, "nom": jeux[0]["nom"],
                        "photo": jeux[0]["photo"], "eq": eq, "adv": equipes[adv]["nom"], "logo": equipes[eq]["logo"]}
                liste.append(dict(base, mj=n, probas=probas, officiel=bool(aligne)))
                if not m.get("started"):
                    options += [dict(base, k=k, p=probas[k], res=None) for k in MARCHES]

    def meilleurs(k):
        return sorted((o for o in options if o["k"] == k), key=lambda o: -o["p"])
    surs = meilleurs("point")
    premier = combine(surs, 3)
    combines = [["Le plus probable", premier], ["Un peu moins sûr", combine(surs, 3, premier)],
                ["Buteurs", combine(meilleurs("but"), 3)], ["Grosse cote aux points", combine(surs, 6)]]

    histo = publie("historique_liiga.json") or {}
    if jour:
        commences = {m["id"] for m in matchs if m.get("started")}
        figes = [c for c in histo.get(jour, []) if c["match"] in commences]
        histo[jour] = figes + [c for c in surs if c["id"] not in [x["id"] for x in figes]][:max(0, 10 - len(figes))]
    par_id = {m["id"]: m for m in finis}
    for c in (c for l in histo.values() for c in l):
        if c["res"] is None and c["saison"] == saison and c["match"] in par_id:
            j = next((j for j in feuille(par_id[c["match"]]).get(c["eq"], []) if j["id"] == c["id"]), None)
            c["res"] = "absent" if j is None else ("oui" if j[c["k"]] >= 1 else "non")
    return {"maj": auj.isoformat(), "joueurs": liste, "combines": [c for c in combines if c[1]]}, histo

try:
    data, histo = calculer()
except Exception as e:
    print("Erreur Liiga", repr(e))
    data = publie("liiga.json") or {"joueurs": [], "combines": []}
    data["erreur"] = repr(e) + " " + str(getattr(e, "url", ""))
    histo = publie("historique_liiga.json")
os.makedirs("site", exist_ok=True)
for nom, contenu in (("liiga.json", data), ("historique_liiga.json", histo)):
    if contenu is not None:
        with open(f"site/{nom}", "w", encoding="utf-8") as fichier:
            json.dump(contenu, fichier, ensure_ascii=False)
