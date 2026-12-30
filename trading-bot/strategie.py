"""Stratégie : suivi de tendance + momentum, avec gestion du risque.

Ce module ne touche ni au réseau ni aux fichiers. Le bot et le backtest
l'utilisent tous les deux, donc ce qui est testé est ce qui est exécuté.
"""
import math


def _moyenne_glissante(valeurs, n):
    sortie, somme = [None] * len(valeurs), 0.0
    for i, v in enumerate(valeurs):
        somme += v
        if i >= n:
            somme -= valeurs[i - n]
        if i >= n - 1:
            sortie[i] = somme / n
    return sortie


def indicateurs(barres, cfg):
    """barres : liste de {date, o, h, l, c}. Renvoie un dict par barre (None si historique trop court)."""
    s = cfg["strategie"]
    c = [b["c"] for b in barres]
    tendance = _moyenne_glissante(c, s["moyenne_tendance"])
    regime = _moyenne_glissante(c, s["moyenne_regime"])
    tr = [barres[0]["h"] - barres[0]["l"]] if barres else []
    rdt = [0.0]
    for i in range(1, len(barres)):
        b = barres[i]
        tr.append(max(b["h"] - b["l"], abs(b["h"] - c[i - 1]), abs(b["l"] - c[i - 1])))
        rdt.append(c[i] / c[i - 1] - 1)
    atr = _moyenne_glissante(tr, s["atr_jours"])
    m1 = _moyenne_glissante(rdt, 63)
    m2 = _moyenne_glissante([r * r for r in rdt], 63)
    besoin = max(s["moyenne_regime"], max(s["momentum_jours"]) + 1)
    sortie = []
    for i, b in enumerate(barres):
        if i + 1 < besoin:
            sortie.append(None)
            continue
        vol = math.sqrt(max(m2[i] - m1[i] ** 2, 1e-10)) * math.sqrt(252)
        mom = sum(c[i] / c[i - n] - 1 for n in s["momentum_jours"]) / len(s["momentum_jours"])
        sortie.append({"date": b["date"], "cloture": c[i], "tendance": tendance[i], "regime": regime[i],
                       "atr": atr[i], "vol": vol, "momentum": mom, "score": mom / vol})
    return sortie


def classement(photo):
    """Titres en tendance haussière avec momentum positif, du meilleur au moins bon."""
    ok = [s for s, i in photo.items() if i and i["cloture"] > i["tendance"] and i["score"] > 0]
    return sorted(ok, key=lambda s: -photo[s]["score"])


def marche_favorable(photo, cfg):
    ref = photo.get(cfg["indice_reference"])
    return bool(ref and ref["cloture"] > ref["regime"])


def ventes(photo, prix, positions, cfg):
    """Met à jour les stops suiveurs et renvoie [(symbole, raison)]."""
    rangs = {s: i + 1 for i, s in enumerate(classement(photo))}
    sortie = []
    for sym, p in positions.items():
        x, ind = prix.get(sym), photo.get(sym)
        if x is None:
            continue
        p["plus_haut"] = max(p["plus_haut"], x)
        if ind:
            p["stop"] = max(p["stop"], p["plus_haut"] - cfg["strategie"]["stop_atr"] * ind["atr"])
        if x <= p["stop"]:
            sortie.append((sym, f"stop touché ({p['stop']:.2f})"))
        elif ind and ind["cloture"] < ind["tendance"]:
            sortie.append((sym, "tendance cassée (sous la moyenne mobile)"))
        elif ind and rangs.get(sym, 999) > cfg["strategie"]["rang_sortie"]:
            sortie.append((sym, "momentum trop faible par rapport aux autres"))
    return sortie


def achats(photo, prix, positions, cash, valeur, cfg, interdits=()):
    """Renvoie ([(symbole, quantité, stop, raison)], [(symbole, motif d'écart)])."""
    s, r = cfg["strategie"], cfg["risque"]
    ordres, ecartes = [], []
    favorable = marche_favorable(photo, cfg)
    groupes = {}
    for sym in positions:
        g = cfg["univers"].get(sym, "autre")
        groupes[g] = groupes.get(g, 0) + 1
    places = s["positions_max"] - len(positions)
    dispo = cash - r["reserve_cash"] * valeur
    for rang, sym in enumerate(classement(photo)[: s["rang_sortie"]], 1):
        if len(ordres) >= min(places, s["achats_max_par_passage"]):
            break
        if sym in positions:
            continue
        ind, x, g = photo[sym], prix.get(sym), cfg["univers"].get(sym, "autre")
        if sym in interdits:
            ecartes.append((sym, "en pause ou bloqué"))
        elif x is None:
            ecartes.append((sym, "pas de prix récent"))
        elif not favorable and sym not in cfg["defensifs"]:
            ecartes.append((sym, "marché global baissier"))
        elif groupes.get(g, 0) >= s["max_par_groupe"]:
            ecartes.append((sym, f"déjà {s['max_par_groupe']} positions « {g} »"))
        elif abs(x / ind["cloture"] - 1) > r["ecart_prix_max"]:
            ecartes.append((sym, "écart de prix anormal depuis la dernière clôture"))
        else:
            distance = s["stop_atr"] * ind["atr"]
            plafond = r["poids_max_crypto"] if sym in cfg["crypto"] else r["poids_max"]
            montant = min(r["risque_par_trade"] * valeur / distance * x, plafond * valeur, dispo)
            if montant < r["ordre_min"] * valeur:
                ecartes.append((sym, "plus assez de cash"))
                continue
            # Arrondi vers le bas : ne jamais dépasser le montant autorisé.
            qte = math.floor(montant / x * 1e6) / 1e6
            ordres.append((sym, qte, x - distance, f"n°{rang} du classement, momentum {ind['momentum']:+.1%}"))
            dispo -= montant
            groupes[g] = groupes.get(g, 0) + 1
    return ordres, ecartes
