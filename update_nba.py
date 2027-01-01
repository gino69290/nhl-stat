"""NBA (ESPN) : probabilités points, rebonds, passes -> site/nba.json et site/historique_nba.json"""
import json, math, os, time, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone

API = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
PALIERS = {"PTS": [10, 15, 20, 25, 30], "REB": [4, 6, 8, 10, 12], "AST": [3, 5, 7, 9]}
NOMS = {"PTS": "points", "REB": "rebonds", "AST": "passes"}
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

def feuille(match):
    """{équipe: [joueurs]} à partir de la feuille de match."""
    res = {}
    for bloc in get(f"{API}/summary?event={match}").get("boxscore", {}).get("players", []):
        st = bloc["statistics"][0]
        noms = [n.upper() for n in (st.get("names") or st.get("labels"))]
        lignes = []
        for a in st["athletes"]:
            if a.get("didNotPlay") or len(a.get("stats", [])) != len(noms):
                continue
            v = dict(zip(noms, a["stats"]))
            try:
                stats = {k: float(v[k]) for k in ("PTS", "REB", "AST", "MIN")}
            except ValueError:
                continue
            j = a["athlete"]
            lignes.append({"id": j["id"], "nom": j["displayName"],
                           "photo": j.get("headshot", {}).get("href", ""), **stats})
        res[bloc["team"]["abbreviation"]] = lignes
    return res

def chance(valeurs, facteur, palier):
    n = len(valeurs)
    m = sum(valeurs) / n
    ecart = max(math.sqrt(sum((x - m) ** 2 for x in valeurs) / (n - 1)), math.sqrt(m), 1)
    z = (palier - 0.5 - m * facteur) / ecart
    return round(50 * math.erfc(z / math.sqrt(2)), 1)

def combine(choix, taille, exclus=()):
    libres = [c for c in choix if c not in exclus]
    res = []
    for c in libres:  # un joueur par match d'abord
        if len(res) < taille and c["match"] not in [r["match"] for r in res]:
            res.append(c)
    for c in libres:
        if len(res) < taille and c["id"] not in [r["id"] for r in res]:
            res.append(c)
    return res if len(res) == taille else []

def calculer():
    jour = (datetime.now(timezone.utc) - timedelta(hours=9)).strftime("%Y%m%d")
    matchs = get(f"{API}/scoreboard?dates={jour}")["events"]
    absents = {}
    for equipe in get(f"{API}/injuries")["injuries"]:
        for b in equipe["injuries"]:
            absents[b["athlete"]["displayName"]] = b["status"]

    equipes = {}
    for m in matchs:
        for c in m["competitions"][0]["competitors"]:
            t = c["team"]
            passes = [e["id"] for e in sorted(get(f"{API}/teams/{t['id']}/schedule")["events"], key=lambda e: e["date"])
                      if e["competitions"][0]["status"]["type"]["completed"]][-15:]
            joueurs, encaisses = {}, []
            for mid in reversed(passes):
                f = feuille(mid)
                encaisses.append(sum(j["PTS"] for eq, l in f.items() if eq != t["abbreviation"] for j in l))
                for j in f.get(t["abbreviation"], []):
                    joueurs.setdefault(j["id"], {"infos": j, "matchs": []})["matchs"].append(j)
            equipes[t["abbreviation"]] = {"logo": t.get("logo", ""), "joueurs": joueurs,
                                          "enc": sum(encaisses) / len(encaisses) if encaisses else None}
    valides = [e["enc"] for e in equipes.values() if e["enc"]]
    moyenne = sum(valides) / len(valides) if valides else 1

    joueurs, options = [], []
    for m in matchs:
        camps = m["competitions"][0]["competitors"]
        for c in camps:
            eq = c["team"]["abbreviation"]
            adv = next(x["team"]["abbreviation"] for x in camps if x is not c)
            f = (equipes[adv]["enc"] or moyenne) / moyenne * (1.02 if c["homeAway"] == "home" else 0.98)
            for pid, d in equipes[eq]["joueurs"].items():
                jeux, infos = d["matchs"], d["infos"]
                statut = absents.get(infos["nom"])
                if len(jeux) < 5 or sum(x["MIN"] for x in jeux) / len(jeux) < 18 or statut in ("Out", "Suspension"):
                    continue
                base = {"match": m["id"], "debut": m["date"], "id": pid, "nom": infos["nom"], "photo": infos["photo"],
                        "eq": eq, "adv": adv, "logo": equipes[eq]["logo"], "doute": bool(statut)}
                ligne = dict(base, mj=len(jeux), stats={})
                for k, paliers in PALIERS.items():
                    vals = [x[k] for x in jeux]
                    probas = {p: chance(vals, f, p) for p in paliers}
                    ligne["stats"][k] = {"moy": round(sum(vals) / len(vals), 1), "probas": probas}
                    if m["status"]["type"]["state"] == "pre" and not statut:
                        for cible, nom in ((75, "sur"), (45, "cote")):
                            ok = [p for p in paliers if probas[p] >= cible]
                            if ok:
                                p = max(ok)
                                options.append(dict(base, type=nom, k=k, palier=p, p=probas[p], res=None))
                joueurs.append(ligne)

    def meilleurs(nom):
        vus, res = set(), []
        for o in sorted((o for o in options if o["type"] == nom), key=lambda o: -o["p"]):
            if o["id"] not in vus:
                vus.add(o["id"])
                res.append(o)
        return res
    surs, cotes = meilleurs("sur"), meilleurs("cote")
    premier = combine(surs, 3)
    combines = [["Le plus probable", premier], ["Un peu moins sûr", combine(surs, 3, premier)],
                ["Grosse cote", combine(cotes, 6)]]

    histo = publie("historique_nba.json") or {}
    anciens = histo.get(jour, [])
    commences = {m["id"] for m in matchs if m["status"]["type"]["state"] != "pre"}
    figes = [c for c in anciens if c["match"] in commences]
    histo[jour] = figes + [c for c in surs if c["id"] not in [x["id"] for x in figes]][:max(0, 10 - len(figes))]
    for c in (c for liste in histo.values() for c in liste):
        if c["res"] is None:
            resume = get(f"{API}/summary?event={c['match']}")
            if resume["header"]["competitions"][0]["status"]["type"]["completed"]:
                j = next((j for j in feuille(c["match"]).get(c["eq"], []) if j["id"] == c["id"]), None)
                c["res"] = "absent" if j is None else ("oui" if j[c["k"]] >= c["palier"] else "non")
    data = {"maj": datetime.now(timezone.utc).isoformat(), "joueurs": joueurs,
            "combines": [c for c in combines if c[1]]}
    return data, histo

try:
    data, histo = calculer()
except Exception as e:  # la NBA ne doit pas bloquer la NHL : on garde la version en ligne
    print("Erreur NBA :", repr(e))
    data, histo = publie("nba.json"), publie("historique_nba.json")
os.makedirs("site", exist_ok=True)
for nom, contenu in (("nba.json", data), ("historique_nba.json", histo)):
    if contenu is not None:
        with open(f"site/{nom}", "w", encoding="utf-8") as fichier:
            json.dump(contenu, fichier, ensure_ascii=False)
