"""Télécharge les stats NHL et calcule les probabilités des matchs à venir -> site/data.json"""
import json, os, re, time, unicodedata, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

WEB = "https://api-web.nhle.com/v1"
REST = "https://api.nhle.com/stats/rest/en"

def get(url):
    for essai in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except Exception as erreur:
            if essai == 2:
                if isinstance(erreur, urllib.error.HTTPError):
                    print("Adresse refusée :", url, erreur.read()[:500])
                raise
            time.sleep(3)

classement = get(f"{WEB}/standings/now")["standings"]
saison = classement[0]["seasonId"]
defense = {t["teamAbbrev"]["default"]: t["goalAgainst"] / t["gamesPlayed"]
           for t in classement if t["gamesPlayed"]}
moyenne = sum(defense.values()) / len(defense)

# Prochaine journée avec des matchs non terminés
matchs = []
for jour in get(f"{WEB}/schedule/now")["gameWeek"]:
    matchs = [g for g in jour["games"] if g["gameState"] in ("FUT", "PRE")]
    if matchs:
        break

def stats(rapport):
    """Lit un rapport de l'API stats par pages de 100 lignes."""
    lignes = []
    while True:
        # Format imposé par la NHL depuis décembre 2026 (celui de nhl.com)
        tri = "wins" if rapport.startswith("goalie") else "points"
        params = urllib.parse.urlencode({
            "isAggregate": "false", "isGame": "false",
            "sort": json.dumps([{"property": tri, "direction": "DESC"},
                                {"property": "playerId", "direction": "ASC"}],
                               separators=(",", ":")),
            "start": len(lignes), "limit": 100,
            "factCayenneExp": "gamesPlayed>=1",
            "cayenneExp": f"gameTypeId=2 and seasonId<={saison} and seasonId>={saison}"},
            quote_via=urllib.parse.quote)
        page = get(f"{REST}/{rapport}?{params}")["data"]
        lignes += page
        if len(page) < 100:
            return lignes

joueurs = stats("skater/summary")

def norme(nom):
    t = unicodedata.normalize("NFKD", nom).encode("ascii", "ignore").decode()
    return re.sub("[^a-z]", "", t.lower())

# Blessures (source ESPN, non officielle)
blessures, blessures_ok = {}, True
try:
    for equipe in get("https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/injuries")["injuries"]:
        for b in equipe["injuries"]:
            blessures[norme(b["athlete"]["displayName"])] = b["status"]
except Exception:
    blessures_ok = False
ABSENT = ("Out", "Injured Reserve", "Suspension")

gardiens = stats("goalie/summary")
arrets = [p for p in gardiens if p["savePct"] is not None]
sv_moyen = sum(p["savePct"] * p["gamesPlayed"] for p in arrets) / sum(p["gamesPlayed"] for p in arrets)

def equipe_de(p):
    return p["teamAbbrevs"].split(",")[-1].strip()

def journal(pid):
    lignes = get(f"{WEB}/player/{pid}/game-log/{saison}/2").get("gameLog", [])
    return sorted(lignes, key=lambda m: m["gameDate"], reverse=True)

def taux(total, n, recents, cle):
    t = total / n
    if recents:
        t = 0.6 * t + 0.4 * sum(m[cle] for m in recents) / len(recents)
    return round(t, 4)

def liste_gardiens(equipe, date_match, presents):
    veille = str(datetime.fromisoformat(date_match).date() - timedelta(days=1))
    choix = []
    for p in arrets:
        statut = blessures.get(norme(p["goalieFullName"]))
        if equipe_de(p) != equipe or statut in ABSENT or (presents and p["playerId"] not in presents):
            continue
        j = journal(p["playerId"])
        fatigue = bool(j and j[0]["gameDate"] == veille and j[0].get("gamesStarted"))
        n = p["gamesPlayed"]
        sv = (p["savePct"] * n + sv_moyen * 10) / (n + 10)  # prudence si peu de matchs
        choix.append((fatigue, -p["gamesStarted"], {
            "nom": p["goalieFullName"], "sv": round(p["savePct"], 3),
            "f": round((1 - sv) / (1 - sv_moyen), 3)}))
    return [c[2] for c in sorted(choix, key=lambda c: c[:2])]

sortie = []
for g in matchs:
    dom, ext = g["homeTeam"]["abbrev"], g["awayTeam"]["abbrev"]
    date_match = g["startTimeUTC"][:10]
    # Feuille de match : publiée peu avant le coup d'envoi
    presents = {r["playerId"] for r in get(f"{WEB}/gamecenter/{g['id']}/play-by-play").get("rosterSpots", [])}
    equipes = {}
    for equipe in (dom, ext):
        effectif = [p for p in joueurs if equipe_de(p) == equipe and p["gamesPlayed"] >= 5
                    and blessures.get(norme(p["skaterFullName"])) not in ABSENT
                    and (not presents or p["playerId"] in presents)]
        effectif.sort(key=lambda p: p["points"], reverse=True)
        logs = [(p, journal(p["playerId"])) for p in effectif[:16]]
        dernier = max((j[0]["gameDate"] for _, j in logs if j), default="")
        liste = []
        for p, j in logs:
            if not presents and (not j or j[0]["gameDate"] != dernier):
                continue  # absent au dernier match de son équipe
            recents, n = j[:10], p["gamesPlayed"]
            liste.append({
                "nom": p["skaterFullName"], "eq": equipe, "mj": n,
                "b": p["goals"], "a": p["assists"], "pts": p["points"],
                "forme": sum(m["points"] for m in recents),
                "doute": blessures.get(norme(p["skaterFullName"])) == "Day-To-Day",
                "lb": taux(p["goals"], n, recents, "goals"),
                "la": taux(p["assists"], n, recents, "assists"),
                "lp": taux(p["points"], n, recents, "points"),
            })
        equipes[equipe] = {
            "joueurs": liste[:12],
            "defense": round(defense.get(equipe, moyenne) / moyenne, 3),
            "gardiens": liste_gardiens(equipe, date_match, presents)}
    sortie.append({"dom": dom, "ext": ext, "debut": g["startTimeUTC"],
                   "officiel": bool(presents), "equipes": equipes})

os.makedirs("site", exist_ok=True)
with open("site/data.json", "w", encoding="utf-8") as fichier:
    json.dump({"maj": datetime.now(timezone.utc).isoformat(), "matchs": sortie, "blessures_ok": blessures_ok}, fichier, ensure_ascii=False)
print(len(sortie), "matchs")
