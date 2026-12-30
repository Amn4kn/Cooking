"""Portefeuille simulé : aucun ordre ne part vers un vrai courtier."""
import csv
import json
import os
from datetime import date as D


class Portefeuille:
    def __init__(self, etat, cfg):
        self.e, self.cfg = etat, cfg

    @classmethod
    def nouveau(cls, cfg):
        k = float(cfg["capital_depart"])
        return cls({"cash": k, "positions": {}, "sommet": k, "arret": None, "pauses": {},
                    "jour": None, "reference": None, "trades": [], "debut": None}, cfg)

    @classmethod
    def charger(cls, chemin, cfg):
        if not os.path.exists(chemin):
            return cls.nouveau(cfg)
        with open(chemin, encoding="utf-8") as f:
            return cls(json.load(f), cfg)

    def sauver(self, chemin):
        tmp = chemin + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.e, f, ensure_ascii=False, indent=1)
        os.replace(tmp, chemin)

    @property
    def positions(self):
        return self.e["positions"]

    def valeur(self, prix=None):
        prix = prix or {}
        return self.e["cash"] + sum(p["qte"] * (prix.get(s) or p["dernier_prix"]) for s, p in self.positions.items())

    def _frais(self, sym):
        return self.cfg["frais"]["crypto" if sym in self.cfg["crypto"] else "standard"]

    def acheter(self, sym, qte, prix, stop, date, raison):
        px = prix * (1 + self._frais(sym))
        if qte <= 0 or sym in self.positions or qte * px > self.e["cash"] + 1e-6:
            raise ValueError(f"achat impossible : {sym} x {qte}")
        self.e["cash"] -= qte * px
        self.positions[sym] = {"qte": qte, "prix_achat": px, "date_achat": date, "stop": stop,
                               "plus_haut": prix, "dernier_prix": prix, "maj": date}
        return self._noter(date, "ACHAT", sym, qte, px, raison, None)

    def vendre(self, sym, prix, date, raison):
        p = self.positions.pop(sym)
        px = prix * (1 - self._frais(sym))
        self.e["cash"] += p["qte"] * px
        self.e["pauses"][sym] = date
        return self._noter(date, "VENTE", sym, p["qte"], px, raison, p["qte"] * (px - p["prix_achat"]))

    def _noter(self, date, sens, sym, qte, px, raison, gain):
        t = {"date": date, "sens": sens, "symbole": sym, "qte": qte, "prix": round(px, 4),
             "montant": round(qte * px, 2), "gain": None if gain is None else round(gain, 2), "raison": raison}
        self.e["trades"].append(t)
        return t

    def evenements(self, sym, splits, dividendes, date):
        """Applique une seule fois les divisions d'actions et dividendes survenus depuis la dernière mise à jour."""
        p, notes = self.positions[sym], []
        for d, ratio in splits:
            if p["maj"] < d <= date:
                p["qte"] *= ratio
                for k in ("prix_achat", "stop", "plus_haut", "dernier_prix"):
                    p[k] /= ratio
                notes.append(f"{sym} : division d'action x{ratio:g}")
        for d, montant in dividendes:
            if p["maj"] < d <= date:
                self.e["cash"] += p["qte"] * montant
                notes.append(f"{sym} : dividende de {p['qte'] * montant:.2f} $")
        p["maj"] = date
        return notes


def ajouter_csv(chemin, ligne):
    neuf = not os.path.exists(chemin)
    with open(chemin, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(ligne))
        if neuf:
            w.writeheader()
        w.writerow(ligne)


def en_pause(pauses, date, jours):
    """Titres vendus il y a moins de `jours` jours : on évite de racheter tout de suite."""
    auj = D.fromisoformat(date)
    return {s for s, d in pauses.items() if (auj - D.fromisoformat(d)).days < jours}
