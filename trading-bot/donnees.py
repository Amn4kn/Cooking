"""Cours de bourse gratuits, sans clé : Yahoo (secours : Stooq) et Binance pour la crypto."""
import csv
import io
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
VARSOVIE = ZoneInfo("Europe/Warsaw")


class ErreurDonnees(Exception):
    pass


def _get(url, essais=3):
    for i in range(essais):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or i == essais - 1:
                raise ErreurDonnees(f"HTTP {e.code}") from e
        except OSError as e:
            if i == essais - 1:
                raise ErreurDonnees(str(e)) from e
        time.sleep(2 ** (i + 1))


def lire_yahoo(texte, ajuste=False):
    res = json.loads(texte)["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    adj = res["indicators"].get("adjclose", [{}])[0].get("adjclose") if ajuste else None
    barres = {}
    for i, ts in enumerate(res["timestamp"]):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c) or min(o, h, l, c) <= 0:
            continue
        k = adj[i] / c if adj and adj[i] else 1.0
        d = datetime.fromtimestamp(ts, NY).date().isoformat()
        barres[d] = {"date": d, "o": o * k, "h": h * k, "l": l * k, "c": c * k}
    ev, m = res.get("events", {}), res["meta"]
    jour = lambda e: datetime.fromtimestamp(e["date"], NY).date().isoformat()
    return {"barres": [barres[d] for d in sorted(barres)],
            "prix": m.get("regularMarketPrice"), "heure": m.get("regularMarketTime"),
            "splits": sorted((jour(e), e["numerator"] / e["denominator"]) for e in ev.get("splits", {}).values()),
            "dividendes": sorted((jour(e), e["amount"]) for e in ev.get("dividends", {}).values()),
            "source": "Yahoo"}


def yahoo(sym, periode="2y", ajuste=False):
    p = urllib.parse.urlencode({"range": periode, "interval": "1d", "events": "div,splits"})
    return lire_yahoo(_get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?{p}"), ajuste)


def lire_stooq(histo, cotation):
    barres = [{"date": x["Date"], "o": float(x["Open"]), "h": float(x["High"]), "l": float(x["Low"]),
               "c": float(x["Close"])} for x in csv.DictReader(io.StringIO(histo))]
    q = next(csv.DictReader(io.StringIO(cotation)))
    prix = heure = None
    if q["Close"] != "N/D":
        prix = float(q["Close"])
        heure = datetime.fromisoformat(f"{q['Date']}T{q['Time']}").replace(tzinfo=VARSOVIE).timestamp()
    return {"barres": barres, "prix": prix, "heure": heure, "splits": [], "dividendes": [], "source": "Stooq"}


def stooq(sym):
    s = sym.lower() + ".us"
    histo = _get(f"https://stooq.com/q/d/l/?s={s}&i=d")
    if not histo.startswith("Date,"):
        raise ErreurDonnees("Stooq n'a pas renvoyé d'historique")
    return lire_stooq(histo, _get(f"https://stooq.com/q/l/?s={s}&f=sd2t2ohlcv&h&e=csv"))


def binance(paire, annees=2):
    debut = int((datetime.now(timezone.utc) - timedelta(days=int(365.25 * annees))).timestamp() * 1000)
    barres = {}
    while True:
        p = urllib.parse.urlencode({"symbol": paire, "interval": "1d", "startTime": debut, "limit": 1000})
        lot = json.loads(_get(f"https://data-api.binance.vision/api/v3/klines?{p}"))
        for k in lot:
            d = datetime.fromtimestamp(k[0] / 1000, timezone.utc).date().isoformat()
            barres[d] = {"date": d, "o": float(k[1]), "h": float(k[2]), "l": float(k[3]), "c": float(k[4])}
        if len(lot) < 1000:
            break
        debut = lot[-1][0] + 1
    b = [barres[d] for d in sorted(barres)]
    return {"barres": b, "prix": b[-1]["c"], "heure": time.time(), "splits": [], "dividendes": [], "source": "Binance"}


def tout_charger(cfg, annees=2, ajuste=False):
    """Renvoie ({symbole: données}, [alertes]). Un titre en échec est ignoré, jamais inventé."""
    sortie, alertes = {}, []
    for sym in cfg["univers"]:
        try:
            if sym in cfg["crypto"]:
                sortie[sym] = binance(cfg["crypto"][sym], annees)
                continue
            try:
                sortie[sym] = yahoo(sym, f"{annees}y", ajuste)
            except (ErreurDonnees, KeyError, TypeError, ValueError, IndexError) as e:
                if ajuste:
                    raise
                alertes.append(f"{sym} : Yahoo indisponible ({e}), essai avec Stooq")
                sortie[sym] = stooq(sym)
        except (ErreurDonnees, KeyError, TypeError, ValueError, IndexError, StopIteration) as e:
            alertes.append(f"{sym} : aucune donnée ({e})")
    return sortie, alertes


def barres_terminees(donnees, cfg, maintenant):
    """Garde les séances finies, et aligne la crypto (7j/7) sur les jours de bourse."""
    ny, utc = maintenant.astimezone(NY), maintenant.astimezone(timezone.utc)
    limite = ny.date() if (ny.hour, ny.minute) >= (16, 15) else ny.date() - timedelta(days=1)
    ref = donnees.get(cfg["indice_reference"])
    seances = {b["date"] for b in ref["barres"]} if ref else set()
    sortie = {}
    for sym, d in donnees.items():
        if sym in cfg["crypto"]:
            hier = (utc.date() - timedelta(days=1)).isoformat()
            sortie[sym] = [b for b in d["barres"] if b["date"] in seances and b["date"] <= hier]
        else:
            sortie[sym] = [b for b in d["barres"] if b["date"] <= limite.isoformat()]
    return sortie


def bourse_ouverte(donnees, cfg, maintenant, retard_max=30 * 60):
    """Horaires de New York + cours récent (un jour férié ne donne pas de cours récent)."""
    ny = maintenant.astimezone(NY)
    if ny.weekday() > 4 or not (9, 30) <= (ny.hour, ny.minute) < (16, 0):
        return False
    ref = donnees.get(cfg["indice_reference"])
    return bool(ref and ref["heure"] and maintenant.timestamp() - ref["heure"] < retard_max)


def prix_frais(donnees, maintenant, retard_max=30 * 60):
    return {s: d["prix"] for s, d in donnees.items()
            if d["prix"] and d["heure"] and maintenant.timestamp() - d["heure"] < retard_max}
