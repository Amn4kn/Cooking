import copy
import json
import os
import random
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone

import backtest
import bot
import donnees as D
import strategie as S
from portefeuille import Portefeuille, en_pause

CFG = bot.charger_config()
OUVERT = datetime(2026, 12, 30, 16, 0, tzinfo=timezone.utc)  # mercredi, 11h00 à New York
FERME = datetime(2026, 12, 30, 2, 0, tzinfo=timezone.utc)


def serie(derive, vol=0.01, n=420, fin=date(2026, 12, 29), graine=1, depart=100.0):
    jours, d = [], fin
    while len(jours) < n:
        if d.weekday() < 5:
            jours.append(d.isoformat())
        d -= timedelta(days=1)
    alea, c, barres = random.Random(graine), depart, []
    for j in reversed(jours):
        o = c
        c = o * (1 + derive + alea.gauss(0, vol))
        barres.append({"date": j, "o": o, "h": max(o, c) * 1.004, "l": min(o, c) * 0.996, "c": c})
    return barres


def marche(maintenant, derive=0.001, **exceptions):
    brut = {}
    for i, s in enumerate(CFG["univers"]):
        b = serie(exceptions.get(s.replace("-", "_"), derive), graine=i)
        brut[s] = {"barres": b, "prix": b[-1]["c"], "heure": maintenant.timestamp() - 60,
                   "splits": [], "dividendes": [], "source": "test"}
    return brut


class TestStrategie(unittest.TestCase):
    def test_pas_de_regard_vers_le_futur(self):
        b = serie(0.0005)
        complet, coupe = S.indicateurs(b, CFG), S.indicateurs(b[:350], CFG)
        for k in ("tendance", "regime", "atr", "score"):
            self.assertAlmostEqual(complet[349][k], coupe[-1][k])

    def test_historique_trop_court(self):
        self.assertIsNone(S.indicateurs(serie(0.001, n=100), CFG)[-1])


class TestPassage(unittest.TestCase):
    def setUp(self):
        self.pf = Portefeuille.nouveau(CFG)

    def passer(self, brut, t=OUVERT, **k):
        return bot.passage(self.pf, brut, CFG, t, **k)

    def test_achats_respectent_les_limites(self):
        brut = marche(OUVERT)
        for _ in range(5):
            self.passer(brut)
            v = self.pf.valeur()
            self.assertGreaterEqual(self.pf.e["cash"], 0)
            self.assertLessEqual(len(self.pf.positions), 6)
            groupes = [CFG["univers"][s] for s in self.pf.positions]
            self.assertTrue(all(groupes.count(g) <= 2 for g in groupes))
            for s, p in self.pf.positions.items():
                plafond = 0.05 if s in CFG["crypto"] else 0.18
                self.assertLessEqual(p["qte"] * p["dernier_prix"], plafond * v * 1.01)
                self.assertLessEqual(p["qte"] * (p["dernier_prix"] - p["stop"]), 0.0102 * v)
        self.assertGreater(len(self.pf.positions), 3)

    def test_marche_baissier_seulement_defensifs(self):
        self.passer(marche(OUVERT, derive=0.0015, SPY=-0.002))
        self.assertTrue(set(self.pf.positions) <= set(CFG["defensifs"]))
        self.assertTrue(self.pf.positions)

    def test_veto(self):
        brut = marche(OUVERT)
        cible = self.passer(copy.deepcopy(brut))["ordres"][0]["symbole"]
        self.pf = Portefeuille.nouveau(CFG)
        self.passer(brut, vetos={cible})
        self.assertNotIn(cible, self.pf.positions)

    def test_stop_vend_puis_pause(self):
        brut = marche(OUVERT)
        self.passer(brut)
        s, p = next(iter(self.pf.positions.items()))
        brut[s]["prix"] = p["stop"] * 0.999
        res = self.passer(brut)
        self.assertEqual([(t["sens"], t["symbole"]) for t in res["ordres"]][0], ("VENTE", s))
        self.assertNotIn(s, self.pf.positions)
        self.assertIn(s, en_pause(self.pf.e["pauses"], "2027-01-03", 5))
        self.assertNotIn(s, en_pause(self.pf.e["pauses"], "2027-01-04", 5))

    def test_prix_suspect_demande_confirmation(self):
        brut = marche(OUVERT)
        self.passer(brut)
        s = next(iter(self.pf.positions))
        brut[s]["prix"] *= 0.5
        self.passer(brut)
        self.assertIn(s, self.pf.positions)
        self.passer(brut)
        self.assertNotIn(s, self.pf.positions)

    def test_arret_de_securite(self):
        brut = marche(OUVERT)
        self.passer(brut)
        self.pf.e["sommet"] = self.pf.valeur() * 1.3
        self.passer(brut)
        self.assertFalse(self.pf.positions)
        self.assertFalse(self.passer(brut)["ordres"])

    def test_perte_du_jour_bloque_les_achats(self):
        brut = marche(OUVERT)
        self.pf.e["jour"] = {"date": "2026-12-30", "valeur": 10400}
        self.assertFalse(self.passer(brut)["ordres"])

    def test_division_et_dividende_une_seule_fois(self):
        self.pf.acheter("AAPL", 10, 200, 180, "2026-12-01", "test")
        avant = self.pf.e["cash"]
        for _ in range(2):
            self.pf.evenements("AAPL", [("2026-12-10", 4.0)], [("2026-12-15", 0.25)], "2026-12-20")
        self.assertAlmostEqual(self.pf.positions["AAPL"]["qte"], 40)
        self.assertAlmostEqual(self.pf.positions["AAPL"]["stop"], 45)
        self.assertAlmostEqual(self.pf.e["cash"] - avant, 10)

    def test_comptabilite(self):
        self.pf.acheter("AAPL", 10, 100, 90, "2026-12-01", "t")
        self.pf.vendre("AAPL", 110, "2026-12-02", "t")
        gain = 10 * (110 * 0.9995 - 100 * 1.0005)
        self.assertAlmostEqual(self.pf.e["cash"], 10000 + gain)
        with self.assertRaises(ValueError):
            self.pf.acheter("AAPL", 1000, 100, 90, "2026-12-03", "t")


class TestProgramme(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.TemporaryDirectory()
        self.addCleanup(self.dossier.cleanup)
        for nom in ("ETAT", "VALEURS", "JOURNAL", "RAPPORT"):
            self.addCleanup(setattr, bot, nom, getattr(bot, nom))
            setattr(bot, nom, os.path.join(self.dossier.name, nom))

    def lancer(self, args, t):
        return bot.main(args, charger=lambda cfg: (marche(t), []), maintenant=t)

    def test_ferme_ou_simulation_n_enregistre_rien(self):
        self.lancer(["passer"], FERME)
        self.lancer(["passer", "--simulation"], OUVERT)
        self.assertFalse(os.path.exists(bot.ETAT))
        self.assertFalse(os.path.exists(bot.JOURNAL))
        with open(bot.RAPPORT, encoding="utf-8") as f:
            self.assertIn("bourse fermée", f.read())

    def test_ouvert_enregistre(self):
        self.lancer(["passer"], OUVERT)
        with open(bot.ETAT, encoding="utf-8") as f:
            self.assertTrue(json.load(f)["positions"])
        self.lancer(["passer"], OUVERT)

    def test_sans_donnees_aucun_ordre(self):
        self.assertEqual(bot.main(["passer"], charger=lambda c: ({}, ["panne"]), maintenant=OUVERT), 1)
        self.assertFalse(os.path.exists(bot.ETAT))


class TestDonnees(unittest.TestCase):
    def test_bourse_ouverte(self):
        self.assertTrue(D.bourse_ouverte(marche(OUVERT), CFG, OUVERT))
        self.assertFalse(D.bourse_ouverte(marche(FERME), CFG, FERME))
        ferie = marche(OUVERT)
        ferie["SPY"]["heure"] = OUVERT.timestamp() - 86400
        self.assertFalse(D.bourse_ouverte(ferie, CFG, OUVERT))

    def test_barre_du_jour_exclue(self):
        brut = marche(OUVERT)
        brut["SPY"]["barres"].append({"date": "2026-12-30", "o": 1, "h": 1, "l": 1, "c": 1})
        self.assertEqual(D.barres_terminees(brut, CFG, OUVERT)["SPY"][-1]["date"], "2026-12-29")

    def test_lire_yahoo(self):
        t = [1782999000 + 86400 * i for i in range(3)]
        q = {"open": [10, None, 12], "high": [11, None, 13], "low": [9, None, 11], "close": [10, None, 12]}
        texte = json.dumps({"chart": {"result": [{
            "timestamp": t, "meta": {"regularMarketPrice": 12.5, "regularMarketTime": t[-1]},
            "indicators": {"quote": [q], "adjclose": [{"adjclose": [5, None, 12]}]},
            "events": {"splits": {"x": {"date": t[1], "numerator": 2, "denominator": 1}}}}]}})
        self.assertEqual([b["c"] for b in D.lire_yahoo(texte)["barres"]], [10, 12])
        self.assertEqual(D.lire_yahoo(texte, ajuste=True)["barres"][0]["h"], 5.5)
        self.assertEqual(D.lire_yahoo(texte)["splits"][0][1], 2)

    def test_lire_stooq(self):
        r = D.lire_stooq("Date,Open,High,Low,Close,Volume\n2026-12-29,1,2,0.5,1.5,9\n",
                         "Symbol,Date,Time,Open,High,Low,Close,Volume\nSPY.US,2026-12-30,17:00:00,1,2,1,1.6,9\n")
        self.assertEqual((r["barres"][0]["c"], r["prix"], r["heure"]), (1.5, 1.6, OUVERT.timestamp()))


class TestBacktest(unittest.TestCase):
    def test_tourne_et_reste_coherent(self):
        cfg = copy.deepcopy(CFG)
        barres = {s: serie(0.0004, 0.012, n=900, graine=i) for i, s in enumerate(cfg["etf"])}
        pf, courbe, indice, _ = backtest.simuler(barres, cfg)
        self.assertEqual(len(courbe), len(indice))
        self.assertTrue(pf.e["trades"])
        self.assertGreaterEqual(pf.e["cash"], 0)
        gains = sum(t["gain"] for t in pf.e["trades"] if t["gain"] is not None)
        latent = sum(p["qte"] * (p["dernier_prix"] - p["prix_achat"]) for p in pf.positions.values())
        self.assertAlmostEqual(courbe[-1][1], 10000 + gains + latent, delta=0.01 * len(pf.e["trades"]))


if __name__ == "__main__":
    unittest.main()
