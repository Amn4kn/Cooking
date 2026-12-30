"""Teste la stratégie sur le passé, frais compris, et la compare à l'indice.

  python3 backtest.py [--annees 10] [--etf]

--etf : seulement les fonds indiciels. C'est le test le plus honnête, car les
actions de la liste ont été choisies en sachant déjà qu'elles avaient monté.
"""
import argparse
import math

import donnees as D
import strategie as S
from bot import charger_config
from portefeuille import Portefeuille, en_pause


def simuler(barres, cfg):
    """Signal à la clôture de la veille, exécution à l'ouverture, stops vérifiés sur le plus bas du jour."""
    ref = cfg["indice_reference"]
    ind = {s: {i["date"]: i for i in S.indicateurs(b, cfg) if i} for s, b in barres.items()}
    jour = {s: {b["date"]: b for b in bs} for s, bs in barres.items()}
    dates = [b["date"] for b in barres[ref]]
    depart = next(i for i, d in enumerate(dates) if d in ind[ref]) + 1
    pf, courbe, arrets, reprise = Portefeuille.nouveau(cfg), [], 0, None
    for i in range(depart, len(dates)):
        hier, d = dates[i - 1], dates[i]
        photo = {s: x[hier] for s, x in ind.items() if hier in x}
        ouv = {s: x[d]["o"] for s, x in jour.items() if d in x}
        valeur = pf.valeur(ouv)
        if reprise is None and valeur < pf.e["sommet"] * (1 - cfg["risque"]["perte_totale_max"]):
            arrets, reprise = arrets + 1, i + 40
            for s in [s for s in pf.positions if s in ouv]:
                pf.vendre(s, ouv[s], d, "arrêt de sécurité")
        if reprise is not None and i >= reprise:
            reprise, pf.e["sommet"] = None, valeur
        if reprise is None:
            for s, raison in S.ventes(photo, ouv, pf.positions, cfg):
                pf.vendre(s, ouv[s], d, raison)
            bloques = en_pause(pf.e["pauses"], d, cfg["strategie"]["pause_apres_vente_jours"])
            for s, q, stop, raison in S.achats(photo, ouv, pf.positions, pf.e["cash"], valeur, cfg, bloques)[0]:
                pf.acheter(s, q, ouv[s], stop, d, raison)
        for s in list(pf.positions):
            b, p = jour[s].get(d), pf.positions[s]
            if b and b["l"] <= p["stop"]:
                pf.vendre(s, min(p["stop"], b["o"]), d, "stop touché")
            elif b:
                p["dernier_prix"], p["plus_haut"] = b["c"], max(p["plus_haut"], b["c"])
        v = pf.valeur()
        pf.e["sommet"] = max(pf.e["sommet"], v)
        courbe.append((d, v))
    base = jour[ref][dates[depart]]["o"]
    indice = [(d, cfg["capital_depart"] * jour[ref][d]["c"] / base) for d, _ in courbe]
    return pf, courbe, indice, arrets


def mesures(courbe, capital):
    v = [capital] + [x for _, x in courbe]
    r = [b / a - 1 for a, b in zip(v, v[1:])]
    m = sum(r) / len(r)
    vol = math.sqrt(sum((x - m) ** 2 for x in r) / len(r)) * math.sqrt(252)
    sommet, creux = v[0], 0.0
    for x in v:
        sommet = max(sommet, x)
        creux = min(creux, x / sommet - 1)
    return {"final": v[-1], "annuel": (v[-1] / v[0]) ** (252 / len(r)) - 1, "vol": vol,
            "creux": creux, "sharpe": m * 252 / vol if vol else 0.0}


def par_annee(courbe, capital):
    fins = {d[:4]: x for d, x in courbe}
    sortie, avant = {}, capital
    for a in sorted(fins):
        sortie[a], avant = fins[a] / avant - 1, fins[a]
    return sortie


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--annees", type=int, default=10)
    a.add_argument("--etf", action="store_true")
    args = a.parse_args()
    cfg = charger_config()
    garder = cfg["etf"] if args.etf else [s for s in cfg["univers"] if s not in cfg["crypto"]]
    cfg["univers"] = {s: g for s, g in cfg["univers"].items() if s in garder}
    brut, alertes = D.tout_charger(cfg, args.annees, ajuste=True)
    print("\n".join(alertes))
    pf, courbe, indice, arrets = simuler({s: d["barres"] for s, d in brut.items()}, cfg)
    k = cfg["capital_depart"]
    b, i = mesures(courbe, k), mesures(indice, k)
    print(f"{len(brut)} titres, du {courbe[0][0]} au {courbe[-1][0]}\n\n| | Bot | {cfg['indice_reference']} sans rien faire |\n|---|---|---|")
    for nom, cle, f in (("Valeur finale", "final", "{:,.0f} $"), ("Rendement par an", "annuel", "{:+.1%}"),
                        ("Pire baisse", "creux", "{:.1%}"), ("Volatilité", "vol", "{:.1%}"), ("Sharpe", "sharpe", "{:.2f}")):
        print(f"| {nom} | {f.format(b[cle])} | {f.format(i[cle])} |")
    ab, ai = par_annee(courbe, k), par_annee(indice, k)
    for an in ab:
        print(f"| {an} | {ab[an]:+.1%} | {ai[an]:+.1%} |")
    v = [t for t in pf.e["trades"] if t["sens"] == "VENTE"]
    if v:
        print(f"\n{len(v)} trades clôturés, {sum(t['gain'] > 0 for t in v) / len(v):.0%} gagnants, {arrets} arrêt(s) de sécurité")


if __name__ == "__main__":
    main()
