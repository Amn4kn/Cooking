# Bot de trading (argent fictif)

Le bot gère un portefeuille **simulé** de 10 000 $ sur des actions, des fonds indiciels et un peu de crypto.
Il utilise de vrais cours, mais aucun ordre ne part chez un courtier : aucun argent réel n'est engagé.

## Ce qu'il fait à chaque passage

1. Il récupère les cours (Yahoo, Stooq en secours, Binance pour la crypto).
2. Il vend les titres dont le stop est touché, la tendance cassée ou le momentum trop faible.
3. Il achète les mieux classés, si le marché global est haussier.
4. Il écrit le résultat dans `RAPPORT.md` et l'historique dans `etat/`.

Si la bourse est fermée, il analyse sans passer d'ordre.

## Garde-fous

| Règle | Valeur |
|---|---|
| Perte visée au maximum par trade (hors trou de cotation) | 1 % du portefeuille |
| Poids maximum d'un titre | 18 % (crypto : 5 %) |
| Positions en même temps | 6, dont 2 par secteur |
| Pas de nouvel achat dans la journée | après -3 % sur la journée |
| Arrêt complet et vente de tout | à -15 % depuis le sommet |

Tout se règle dans `config.json`.

## Commandes

```
python3 bot.py passer --simulation    # voir ce qu'il ferait
python3 bot.py passer                 # passer les ordres simulés
python3 bot.py passer --veto NVDA --motif "résultats demain"
python3 bot.py reprendre              # relancer après un arrêt de sécurité
python3 backtest.py --etf             # tester sur 10 ans de passé
python3 -m unittest                   # tests
```

## Limites

- Rien ne garantit un gain. Un bon résultat passé ou simulé peut devenir une perte.
- Les stops ne sont vérifiés qu'à chaque passage : le prix peut tomber plus bas entre deux.
- La simulation compte des frais estimés, mais ni les impôts ni le change euro/dollar.

## Résultat du test sur le passé (octobre 2017 à décembre 2026, frais compris)

| | Par an | Pire baisse |
|---|---|---|
| Bot, ETF seuls (test le plus honnête) | +3,4 % | -18,0 % |
| Bot, ETF + actions (flatté : actions choisies en connaissant leur parcours) | +8,8 % | -12,2 % |
| Indice SPY acheté une fois et gardé | +14,0 % | -33,7 % |

Le bot limite les baisses mais rapporte moins que l'indice. Six réglages ont été essayés, aucun ne fait mieux.
