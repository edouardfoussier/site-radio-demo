# Prompt à donner à l’agent vidéo

Réalise une vidéo de démonstration de **180 secondes exactement**, pour un jury de hackathon. Le public doit comprendre pourquoi un opérateur reporte une maintenance électrique et en autorise une autre. Livre un MP4 1920 × 1080, 30 images/seconde, avec la voix off anglaise de `pitch-3-min.md` et les sous-titres anglais correspondants. Les phrases françaises de ce découpage servent de repères de montage. Reprends le texte du pitch pour la narration et utilise l’anglais pour les incrustations. Fais entendre une personne qui guide le jury dans le produit. Priorité aux captures d’écran authentiques, au texte lisible et à quelques secondes de silence pour lire les jauges.

## Matériel

Depuis la machine de démo, ouvre les écrans suivants.

- [Poste de conduite pour la ligne 19](http://127.0.0.1:8768/case14/live#ligne-19)
- [Poste de conduite pour la ligne 12](http://127.0.0.1:8768/case14/live#ligne-12)
- [Résultats et architecture](http://127.0.0.1:8768/case14/resultats)
- Rejeux en lecture seule des décisions déjà enregistrées. [Ligne 19](http://127.0.0.1:8768/case14#ligne-19) et [ligne 12](http://127.0.0.1:8768/case14#ligne-12)

Le dossier `docs/demo-case14/` du dépôt contient la voix off prête à lire dans `pitch-3-min.md`, un plan de la scène réelle dans `reseau-case14-3d.mp4` (13,44 secondes, format 1440 × 940), une image du réseau et le schéma `schema-flux-case14.svg`. Conserve les proportions du plan existant. Si tu travailles sur une autre machine, utilise les captures fournies ou demande les prises manquantes à l’équipe. Les adresses locales s’ouvrent sur la machine du projet. Si la page des résultats manque à la prise, compose son tableau avec les chiffres ci-dessous et indique « Backtest ERCOT · zone COAST ». Le schéma SVG peut illustrer l’architecture.

## Découpage et narration

| Timecode | Durée | Image et propos |
|---|---:|---|
| 0:00–0:22 | 22 s | Ouvrir directement sur les travaux demandés sur L19 et la carte 3D immobile. Poser la question « Peut-on couper cette ligne pendant deux heures ? ». Expliquer qu’une coupure déplacerait le courant vers d’autres lignes. Garder la réponse pour la suite. |
| 0:22–1:04 | 42 s | Montrer le backtest de consommation réelle de la zone COAST au Texas, du 25 au 30 juillet 2021. Lire « 144 prévisions du point horaire suivant ». Faire apparaître l’erreur absolue moyenne, **112 MW avec Timestral, 628 MW en prolongeant la dernière mesure**. Au seuil historique de **18 772 MW**, 44 heures dépassent le seuil. Afficher 43/44 et 38/44 heures détectées, puis 0 et 6 heures en fausse alerte, Timestral en premier dans chaque paire. Ces comptes concernent cette zone et ces six jours. |
| 1:04–1:26 | 22 s | Revenir à la carte avec le libellé « Grid2Op · réseau synthétique case14 ». Montrer les 14 postes et les 20 lignes. Expliquer comment Timestral prévoit la consommation et la production du réseau simulé, puis comment Grid2Op estime la circulation du courant si la ligne sortait pour travaux. |
| 1:26–2:06 | 40 s | L19. Utiliser une prise du lancement de la comparaison ou le clip de la carte. Garder ensemble « 95,5 % sans Timestral » et « 138,9 % avec Timestral », en pourcentages de la limite thermique. Montrer **L19 demandée pour les travaux** et **L9 menacée de surcharge**. Cadrer la recommandation réelle de Mistral Large 4 et les boutons. Passer au rejeu de L19. Filmer le résultat « Ligne maintenue en service. Aucune commutation. », puis la note de rejeu sur la coupure hypothétique. Faire lire « Si L19 avait été ouverte, le pic aurait atteint **138,6 %** dans Grid2Op ». Garder ce chiffre dans le plan du scénario de coupure. |
| 2:06–2:33 | 27 s | L12. Montrer les prévisions **81,1 % avec Timestral** et **76,9 % avec la dernière mesure**. Laisser voir l’avis de l’agent. Couper vers le rejeu de l’autorisation humaine déjà enregistrée. Mettre côte à côte « 81,1 % prévu » et « 92,2 % mesuré après coupure simulée ». Une commutation, 24 pas de cinq minutes. Dire que le modèle a sous-estimé ce pic et que la limite thermique a tenu dans la simulation. |
| 2:33–3:00 | 27 s | Montrer le schéma de l’application, puis un extrait lisible du run ClickHouse de L12 et de **sa propre trace Langfuse**, accessible depuis le rejeu. Cadrer les étapes `assess_outage`, `human-approval` et `simulate-approved-outage`. L’attente humaine dure 2 min 01 s dans cette trace. Terminer sur la carte et la phrase « Pour chaque intervention, l’équipe de relève peut retrouver la prévision, le choix et son résultat. » |

## Preuves et montage

Le kit de tournage contient aussi des captures réelles dans `captures/` : le backtest ERCOT, les résultats Grid2Op, l’architecture et les deux replays de décisions. Pour filmer le SQL de la dernière séquence, utilise la console du projet et cette requête en lecture seule.

```sql
SELECT run_id, trace_id,
       JSONExtractString(payload, 'forecasts', 1, 'model') AS modele,
       JSONExtractString(payload, 'approval') AS validation
FROM default.grid_runs FINAL
WHERE run_id = toUUID('cef5637d-3303-46bc-a4d3-965611301a96')
```

La trace associée à L12 contient sept observations et les évaluations positives `outage_call_correct` et `reviewer_approved`. Affiche l’une de ces évaluations. Langfuse fournit les nombres de tokens des générations. Le coût monétaire de ces générations est non renseigné.

Le chemin à raconter est « mesures passées → Timestral et référence → évaluation Grid2Op → avis Mistral Large 4 → choix humain → exécution dans Grid2Op ». ClickHouse conserve les événements et les résultats des consultations. La trace Langfuse relie les appels d’outils, la réponse du modèle et la décision enregistrée. L’historique régional ERCOT et le réseau synthétique constituent deux expériences distinctes.

Pour retrouver le bon exemple dans ClickHouse, le run de **L12** est `cef5637d-3303-46bc-a4d3-965611301a96`, trace `fafe003acad9bb2c3f7c912301e9c189`. Celui de **L19** est `f013ac95-974b-41db-b610-5b534cabf732`, trace `0509e7b02aff33a4c2dfdf367bdc5616`. Si les interfaces privées ne sont pas accessibles au montage, filme le rejeu qui lit ClickHouse et montre son lien vers Langfuse. Masque les identifiants de connexion, mots de passe et clés d’API. Recadre les éléments pertinents, sans reconstruire un faux écran de preuve.

Privilégie les décisions déjà archivées. Seul un opérateur humain peut valider une nouvelle manœuvre. Une coupe au montage peut raccourcir l’attente du calcul. Garde visible la transition entre prévision, choix humain et résultat observé. Utilise le terme « simulé » pour les manœuvres et les surcharges case14. Avant livraison, vérifie la durée à la seconde, la lisibilité des chiffres et la cohérence entre la ligne sélectionnée, l’identifiant du run et la trace affichée.
