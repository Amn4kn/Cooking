"""Bot de trading en argent FICTIF. Usage :

  python3 bot.py passer                     analyse puis passe les ordres simulés
  python3 bot.py passer --simulation        montre ce qui serait fait, sans rien changer
  python3 bot.py passer --veto NVDA --motif "résultats demain"   refuse un achat
  python3 bot.py reprendre                  relance après un arrêt de sécurité
"""
import argparse
import copy
import json
import os
from datetime import datetime, timezone

import donnees as D
import strategie as S
from portefeuille import Portefeuille, ajouter_csv, en_pause

ICI = os.path.dirname(os.path.abspath(__file__))
ETAT = os.path.join(ICI, "etat", "portefeuille.json")
VALEURS = os.path.join(ICI, "etat", "valeurs.csv")
JOURNAL = os.path.join(ICI, "etat", "journal.csv")
RAPPORT = os.path.join(ICI, "RAPPORT.md")


def charger_config():
    with open(os.path.join(ICI, "config.json"), encoding="utf-8") as f:
        return json.load(f)


def filtrer_suspects(pf, prix, cfg, alertes):
    """Un prix qui saute de plus de 30 % n'est accepté que s'il est confirmé au passage suivant."""
    for sym, p in pf.positions.items():
        x = prix.get(sym)
        if x is None:
            alertes.append(f"{sym} : pas de prix récent, position laissée telle quelle")
        elif abs(x / p["dernier_prix"] - 1) > cfg["risque"]["prix_suspect"]:
            vu = p.get("prix_suspect")
            if vu and abs(x / vu - 1) < 0.10:
                p.pop("prix_suspect")
            else:
                p["prix_suspect"] = x
                del prix[sym]
                alertes.append(f"{sym} : prix suspect ({x:.2f} $), à confirmer au prochain passage")
        else:
            p.pop("prix_suspect", None)


def maj_reference(pf, brut, prix, cfg, date):
    """Combien vaudrait le même argent placé simplement sur l'indice (dividendes réinvestis)."""
    sym = cfg["indice_reference"]
    x = prix.get(sym)
    if x is None:
        return
    ref = pf.e["reference"]
    if ref is None:
        pf.e["reference"] = {"qte": cfg["capital_depart"] / x, "maj": date, "valeur": cfg["capital_depart"]}
        return
    for d, ratio in brut[sym]["splits"]:
        if ref["maj"] < d <= date:
            ref["qte"] *= ratio
    for d, m in brut[sym]["dividendes"]:
        if ref["maj"] < d <= date:
            ref["qte"] *= 1 + m / x
    ref.update(maj=date, valeur=ref["qte"] * x)


def passage(pf, brut, cfg, maintenant, vetos=()):
    """Un passage complet. Modifie pf. Renvoie tout ce qu'il faut pour le rapport."""
    date = maintenant.astimezone(D.NY).date().isoformat()
    r, alertes, notes, ordres, ecartes = cfg["risque"], [], [], [], []
    photo = {}
    for sym, barres in D.barres_terminees(brut, cfg, maintenant).items():
        ind = S.indicateurs(barres, cfg)
        if ind and ind[-1]:
            photo[sym] = ind[-1]
    prix = D.prix_frais(brut, maintenant)
    ref = photo.get(cfg["indice_reference"])
    for sym in [s for s, i in photo.items() if ref and i["date"] < ref["date"]]:
        alertes.append(f"{sym} : historique en retard, ignoré")
        del photo[sym]

    for sym in list(pf.positions):
        if sym in brut:
            notes += pf.evenements(sym, brut[sym]["splits"], brut[sym]["dividendes"], date)
    filtrer_suspects(pf, prix, cfg, alertes)
    for sym, p in pf.positions.items():
        p["dernier_prix"] = prix.get(sym, p["dernier_prix"])
    maj_reference(pf, brut, prix, cfg, date)
    pf.e["debut"] = pf.e["debut"] or date

    valeur = pf.valeur()
    pf.e["sommet"] = max(pf.e["sommet"], valeur)
    if not pf.e["jour"] or pf.e["jour"]["date"] != date:
        pf.e["jour"] = {"date": date, "valeur": valeur}

    if not pf.e["arret"] and valeur < pf.e["sommet"] * (1 - r["perte_totale_max"]):
        pf.e["arret"] = date
    if pf.e["arret"]:
        alertes.append(f"ARRÊT DE SÉCURITÉ depuis le {pf.e['arret']} : perte de plus de "
                       f"{r['perte_totale_max']:.0%} depuis le sommet. Aucun achat tant que « reprendre » n'est pas lancé.")
        for sym in [s for s in pf.positions if s in prix]:
            ordres.append(pf.vendre(sym, prix[sym], date, "arrêt de sécurité"))
    else:
        for sym, raison in S.ventes(photo, prix, pf.positions, cfg):
            ordres.append(pf.vendre(sym, prix[sym], date, raison))
        if valeur < pf.e["jour"]["valeur"] * (1 - r["perte_jour_max"]):
            alertes.append(f"Plus de {r['perte_jour_max']:.0%} de perte aujourd'hui : pas de nouvel achat")
        elif not ref:
            alertes.append("Indice de référence indisponible : pas de nouvel achat")
        else:
            bloques = en_pause(pf.e["pauses"], date, cfg["strategie"]["pause_apres_vente_jours"]) | set(vetos)
            # Les frais d'achat sont couverts par la réserve de cash.
            plan, ecartes = S.achats(photo, prix, pf.positions, pf.e["cash"], valeur, cfg, bloques)
            for sym, qte, stop, raison in plan:
                ordres.append(pf.acheter(sym, qte, prix[sym], stop, date, raison))
    return {"date": date, "photo": photo, "ordres": ordres, "ecartes": ecartes, "alertes": alertes, "notes": notes}


def rapport(pf, res, cfg, maintenant, mode, alertes, motif=None):
    v, k = pf.valeur(), cfg["capital_depart"]
    ventes = [t for t in pf.e["trades"] if t["sens"] == "VENTE"]
    L = ["# Rapport du bot (argent fictif)", "",
         f"**{maintenant.astimezone(D.NY):%Y-%m-%d %H:%M} à New York** · {mode}", "",
         "| | |", "|---|---|",
         f"| Valeur du portefeuille | **{v:,.2f} $** ({v / k - 1:+.2%} depuis le départ) |",
         f"| Cash | {pf.e['cash']:,.2f} $ |"]
    if pf.e["reference"]:
        ref = pf.e["reference"]["valeur"]
        L.append(f"| Même somme placée sur {cfg['indice_reference']} | {ref:,.2f} $ ({ref / k - 1:+.2%}) |")
    L.append(f"| Baisse depuis le sommet | {v / pf.e['sommet'] - 1:.2%} (arrêt à -{cfg['risque']['perte_totale_max']:.0%}) |")
    if ventes:
        L.append(f"| Trades clôturés | {len(ventes)}, dont {sum(t['gain'] > 0 for t in ventes)} gagnants, "
                 f"résultat {sum(t['gain'] for t in ventes):+,.2f} $ |")
    L.append(f"| Marché global | {'haussier' if S.marche_favorable(res['photo'], cfg) else 'baissier ou inconnu'} |")
    L += ["", "## Ordres de ce passage", ""]
    L += [f"- **{t['sens']} {t['symbole']}** : {t['qte']:g} à {t['prix']:,.2f} $ ({t['montant']:,.2f} $), {t['raison']}"
          + (f", résultat {t['gain']:+,.2f} $" if t["gain"] is not None else "") for t in res["ordres"]] or ["Aucun."]
    if motif:
        L.append(f"- Veto : {motif}")
    L += ["", "## Positions", ""]
    if pf.positions:
        L += ["| Titre | Achat | Prix | Résultat | Stop | Poids |", "|---|---|---|---|---|---|"]
        for s, p in sorted(pf.positions.items()):
            L.append(f"| {s} | {p['prix_achat']:,.2f} | {p['dernier_prix']:,.2f} | "
                     f"{p['dernier_prix'] / p['prix_achat'] - 1:+.2%} | {p['stop']:,.2f} | {p['qte'] * p['dernier_prix'] / v:.1%} |")
    else:
        L.append("Aucune.")
    L += ["", "## Classement des titres", "", "| Rang | Titre | Momentum | Volatilité |", "|---|---|---|---|"]
    for i, s in enumerate(S.classement(res["photo"])[:10], 1):
        L.append(f"| {i} | {s} | {res['photo'][s]['momentum']:+.1%} | {res['photo'][s]['vol']:.0%} |")
    for titre, lignes in (("Non achetés", [f"{s} : {m}" for s, m in res["ecartes"]]),
                          ("Dividendes et divisions", res["notes"]), ("Alertes", alertes + res["alertes"])):
        if lignes:
            L += ["", f"## {titre}", ""] + [f"- {x}" for x in lignes]
    return "\n".join(L) + "\n"


def main(argv=None, charger=D.tout_charger, maintenant=None):
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = a.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("passer")
    p.add_argument("--simulation", action="store_true")
    p.add_argument("--veto", action="append", default=[])
    p.add_argument("--motif")
    sp.add_parser("reprendre")
    args = a.parse_args(argv)

    cfg = charger_config()
    pf = Portefeuille.charger(ETAT, cfg)
    if args.cmd == "reprendre":
        pf.e["arret"], pf.e["sommet"] = None, pf.valeur()
        pf.sauver(ETAT)
        print("Bot relancé.")
        return 0

    brut, alertes = charger(cfg)
    maintenant = maintenant or datetime.now(timezone.utc)
    if cfg["indice_reference"] not in brut:
        print("Cours indisponibles, aucun ordre passé :\n" + "\n".join(alertes))
        return 1
    ouverte = D.bourse_ouverte(brut, cfg, maintenant)
    if not ouverte:
        # Bourse fermée : aucun prix n'est considéré comme exécutable, crypto comprise.
        for d in brut.values():
            d["heure"] = None
    reel = ouverte and not args.simulation
    travail = pf if reel else Portefeuille(copy.deepcopy(pf.e), cfg)
    vetos = {v.upper() for v in args.veto}
    res = passage(travail, brut, cfg, maintenant, vetos)
    mode = ("ordres simulés exécutés" if reel else "SIMULATION, rien n'est enregistré" if ouverte
            else "bourse fermée, analyse seulement")
    if not ouverte:
        res["alertes"] = [x for x in res["alertes"] if "pas de prix récent" not in x]
        res["ecartes"] = []
    texte = rapport(travail, res, cfg, maintenant, mode, alertes,
                    f"{', '.join(sorted(vetos))} ({args.motif or 'sans motif'})" if vetos else None)
    if reel:
        pf.sauver(ETAT)
        for t in res["ordres"]:
            ajouter_csv(JOURNAL, t)
        ajouter_csv(VALEURS, {"heure_utc": f"{maintenant:%Y-%m-%dT%H:%M}", "valeur": round(pf.valeur(), 2),
                              "cash": round(pf.e["cash"], 2), "indice": round(pf.e["reference"]["valeur"], 2)})
    if not args.simulation:
        with open(RAPPORT, "w", encoding="utf-8") as f:
            f.write(texte)
    print(texte)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
