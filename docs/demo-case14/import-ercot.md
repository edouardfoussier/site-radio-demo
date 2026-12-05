# Reproduire les données ERCOT du tableau de bord

L’import utilise le fichier Parquet du [jeu ERCOT de Chronos](https://huggingface.co/datasets/autogluon/chronos_datasets/tree/main/ercot). Il accepte le format original à huit séries et le fichier aplati `ercot-zones-horaires.parquet`. Les prévisions COAST sont celles conservées dans `site-radio-3d/operations/meter.json`. Depuis la racine du dépôt, avec les paramètres SQL de l’équipe dans le fichier privé `.env.clickhouse.local`, lancer cette commande en adaptant le chemin.

```sh
uv run --no-project --python 3.12 --with pyarrow --with requests --env-file .env.clickhouse.local \
  python site-radio-3d/operations/import_ercot.py --history /chemin/vers/ercot-zones-horaires.parquet
```

Le compte SQL doit pouvoir créer et lire les deux tables ci-dessous et y insérer des lignes. L’import compare chaque clé et chaque valeur existantes à la source, complète un lot partiel et relit le lot. Il s’arrête si les valeurs divergent. Un second passage sur les mêmes fichiers insère zéro ligne.

| Table | Contenu |
|---|---|
| `ercot_chronos_hourly` | 1 238 976 couples zone et heure de 2004 à 2021. Les 18 valeurs manquantes de chacune des huit zones sont stockées comme `NULL`. Les heures conservent l’horloge de la source, dont le fuseau est indéterminé. |
| `ercot_coast_backtest` | 144 heures cibles du 25 au 30 juillet 2021, avec la mesure observée, la médiane de Timestral, la dernière mesure prolongée et le seuil antérieur de 18 772,365234375 MW. Le champ `backtest_id` vaut `coast-2021-07-25-30`. |

Chaque prédiction utilise les 192 mesures horaires qui se terminent à `cutoff_time` pour prévoir la mesure suivante à `target_time`. La préparation du site applique un décalage d’affichage d’une heure. Les valeurs d’évaluation ont la précision du fichier archivé (quatre décimales). Le fichier identifie la famille Timestral et ne précise ni la taille des poids ni la date d’inférence. `generated_at` reste donc nul. `imported_at` date l’ajout de la ligne à ClickHouse.

Cette requête recalcule les erreurs et les alertes sur les mêmes heures.

```sql
SELECT
    count() AS heures,
    countIf(observed_mw > threshold_mw) AS heures_fortes,
    avg(abs(timestral_mw - observed_mw)) AS mae_timestral,
    avg(abs(persistence_mw - observed_mw)) AS mae_persistance,
    countIf(observed_mw > threshold_mw AND timestral_mw > threshold_mw) AS detections_timestral,
    countIf(observed_mw <= threshold_mw AND timestral_mw > threshold_mw) AS fausses_alertes_timestral,
    countIf(observed_mw > threshold_mw AND persistence_mw > threshold_mw) AS detections_persistance,
    countIf(observed_mw <= threshold_mw AND persistence_mw > threshold_mw) AS fausses_alertes_persistance
FROM ercot_coast_backtest FINAL
WHERE backtest_id = 'coast-2021-07-25-30' AND zone = 'COAST'
```
