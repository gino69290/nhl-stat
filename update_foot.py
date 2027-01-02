"""Championship (ESPN) : buts, passes, tirs cadrés -> site/foot.json"""
import json, math, os, time, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone

API = "https://site.api.espn.com/apis/site/v2/sports/soccer/eng.2"
MARCHES = {"but": "totalGoals", "decisif": None, "cadre": "shotsOnTarget"}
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
    """{équipe: [joueurs alignés]} à partir de la feuille de match."""
    res = {}
    for bloc in get(f"{API}/summary?event={match}").get("rosters", []):
        lignes = []
        for a in bloc.get("roster", []):
            v = {x["name"]: x.get("value", 0) for x in a.get("stats", [])}
            if not (a.get("starter") or a.get("subbedIn")) or "totalGoals" not in v:
                continue
            j = a["athlete"]
            buts, passes = v["totalGoals"], v.get("goalAssists", 0)
            lignes.append({"id": j["id"], "nom": j["displayName"], "but": buts,
                           "decisif": buts + passes, "cadre": v.get("shotsOnTarget", 0)})
        res[bloc["team"]["id"]] = lignes
    return res

def termine(resume):
    return resume["header"]["competitions"][0]["status"]["type"]["completed"]

def combine(choix, taille, exclus=()):
    res = []
    for c in choix:  # un joueur par match
        if c not in exclus and len(res) < taille and c["match"] not in [r["match"] for r in res]:
            res.append(c)
    return res if len(res) == taille else []

def calculer():
    auj = datetime.now(timezone.utc)
    # ESPN refuse les plages de dates (erreur 400) : un appel par jour
    trouves = {}
    for i in range(-1, 8):
        for m in get(f"{API}/scoreboard?dates={auj + timedelta(days=i):%Y%m%d}").get("events", []):
            trouves[m["id"]] = m
    avenir = sorted((m for m in trouves.values() if m["status"]["type"]["state"] != "post"),
                    key=lambda m: m["date"])
    jour = avenir[0]["date"][:10] if avenir else None
    matchs = [m for m in avenir if m["date"][:10] == jour]

    equipes = {}
    for m in matchs:
        for c in m["competitions"][0]["competitors"]:
            t = c["team"]
            passes = [e["id"] for e in sorted(get(f"{API}/teams/{t['id']}/schedule")["events"], key=lambda e: e["date"])
                      if e["competitions"][0]["status"]["type"]["completed"]][-12:]
            joueurs, encaisses = {}, []
            for mid in reversed(passes):
                resume = get(f"{API}/summary?event={mid}")
                encaisses += [float(x.get("score") or 0) for x in resume["header"]["competitions"][0]["competitors"]
                              if x["id"] != t["id"]]
                for j in feuille(mid).get(t["id"], []):
                    joueurs.setdefault(j["id"], []).append(j)
            equipes[t["id"]] = {"nom": t["abbreviation"], "logo": t.get("logo", ""), "joueurs": joueurs,
                                "enc": sum(encaisses) / len(encaisses) if encaisses else None}
    valides = [e["enc"] for e in equipes.values() if e["enc"]]
    moyenne = sum(valides) / len(valides) if valides else 1

    joueurs, options = [], []
    for m in matchs:
        camps = m["competitions"][0]["competitors"]
        officiels = {a["athlete"]["id"] for b in get(f"{API}/summary?event={m['id']}").get("rosters", [])
                     for a in b.get("roster", []) if a.get("starter")}
        for c in camps:
            eq = c["team"]["id"]
            adv = next(x["team"]["id"] for x in camps if x is not c)
            f = (equipes[adv]["enc"] or moyenne) / moyenne * (1.08 if c["homeAway"] == "home" else 0.92)
            for pid, jeux in equipes[eq]["joueurs"].items():
                if len(jeux) < 5 or (officiels and pid not in officiels):
                    continue
                n = len(jeux)
                probas = {k: round(100 * (1 - math.exp(-sum(x[k] for x in jeux) / n * f)), 1) for k in MARCHES}
                base = {"match": m["id"], "debut": m["date"], "id": pid, "nom": jeux[0]["nom"], "eq": equipes[eq]["nom"],
                        "eqid": eq, "adv": equipes[adv]["nom"], "logo": equipes[eq]["logo"]}
                joueurs.append(dict(base, mj=n, probas=probas, officiel=bool(officiels)))
                if m["status"]["type"]["state"] == "pre":
                    options += [dict(base, k=k, p=probas[k], res=None) for k in MARCHES]

    def meilleurs(marches):
        vus, res = set(), []
        for o in sorted((o for o in options if o["k"] in marches), key=lambda o: -o["p"]):
            if o["id"] not in vus:
                vus.add(o["id"])
                res.append(o)
        return res
    surs = meilleurs(("decisif", "cadre"))
    premier = combine(surs, 3)
    combines = [["Le plus probable", premier], ["Un peu moins sûr", combine(surs, 3, premier)],
                ["Buteurs", combine(meilleurs(("but",)), 3)]]

    histo = publie(f"historique_foot_{ligue}.json") or {}
    if jour:
        commences = {m["id"] for m in matchs if m["status"]["type"]["state"] != "pre"}
        figes = [c for c in histo.get(jour, []) if c["match"] in commences]
        histo[jour] = figes + [c for c in surs if c["id"] not in [x["id"] for x in figes]][:max(0, 10 - len(figes))]
    for c in (c for liste in histo.values() for c in liste):
        if c["res"] is None and termine(get(f"{API}/summary?event={c['match']}")):
            j = next((j for j in feuille(c["match"]).get(c["eqid"], []) if j["id"] == c["id"]), None)
            c["res"] = "absent" if j is None else ("oui" if j[c["k"]] >= 1 else "non")
    data = {"maj": auj.isoformat(), "joueurs": joueurs, "combines": [c for c in combines if c[1]]}
    return data, histo

LIGUES = ["eng.2", "eng.1", "fra.1", "esp.1", "ita.1", "ger.1"]
os.makedirs("site", exist_ok=True)
for ligue in LIGUES:  # une ligue en échec ne bloque pas les autres
    API = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{ligue}"
    try:
        data, histo = calculer()
    except Exception as e:
        print("Erreur Foot", ligue, repr(e))
        data = publie(f"foot_{ligue}.json") or {"joueurs": [], "combines": []}
        data["erreur"] = repr(e) + " " + str(getattr(e, "url", ""))
        histo = publie(f"historique_foot_{ligue}.json")
    for nom, contenu in ((f"foot_{ligue}.json", data), (f"historique_foot_{ligue}.json", histo)):
        if contenu is not None:
            with open(f"site/{nom}", "w", encoding="utf-8") as fichier:
                json.dump(contenu, fichier, ensure_ascii=False)
