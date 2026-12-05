# Site Radio operator console

## Operator contact in the Case 14 console

Open [Grid Operations](http://127.0.0.1:8768/case14/live) on the demo machine. **on desk** opens the operator chat. The [results page](http://127.0.0.1:8768/case14/resultats) is available in English from the top bar.

1. On the machine running the demo, configure the private `site-radio-3d/operations/.env` using [the example](.env.example). Set `SITE_RADIO_LISTEN=twilio` for Twilio speech recognition. Start the server on the port used by the tunnel, for example `site-radio-3d/operations/.venv/bin/python site-radio-3d/operations/server.py --port 8768`.
2. Before filming, open `/phone/health` on localhost and on `SITE_RADIO_PUBLIC_URL`. Both responses must contain the same `instance` value for Twilio’s callback to reach this consultation. This check is read-only.
3. Run the simulation and wait for the Timestral recommendation. Select **on the go** to call the configured operator. The operator can choose on the phone and see the Grid2Op result on the console. Selecting **on the go** before a consultation starts places a briefing-only call. **Run with phone call** does both in one step: it runs the simulation and the server dials as soon as the Mistral recommendation arrives. The button appears only when the phone line is configured.

The default Mistral shift replays CINECA telemetry from July 2021. Every five simulated minutes, embedded ClickHouse (chDB) selects the last 96 available readings and calls Timestral through its SQL `url()` function. It forecasts the watched cooling unit and Slurm arrivals for the next 5, 10 and 15 minutes. The first watched unit is the hottest. Mistral can select the next one. Other zones use persistence when estimating action costs. Auxiliary Chronos feeds are separate archives.

## Start

Run these commands from the workbench root. Use Python 3.11 or 3.12 for the Site Radio environment. Install the two environments once.

```sh
python3 -m venv site-radio-3d/operations/.venv
site-radio-3d/operations/.venv/bin/python -m pip install -r site-radio-3d/operations/requirements.txt
uv sync --locked --project timestral_api
```

Set `MISTRAL_API_KEY` in `site-radio-3d/operations/.env`. Add `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and your project's `LANGFUSE_BASE_URL` to send model, SQL, tool and evaluation events to Langfuse. Restart the console after changing credentials.

In one terminal start Timestral. If the weights already exist in `runs/site-radio/Timestral-5M/`, the service loads them locally. Otherwise it downloads them on first inference.

```sh
TIMESTRAL_WEIGHTS_DIR="$PWD/runs/site-radio" TIMESTRAL_MODEL=timestral-5m OMP_NUM_THREADS=2 timestral_api/.venv/bin/python -m uvicorn server:app --app-dir timestral_api --host 127.0.0.1 --port 8766 --no-access-log
```

Alternatively set `TIMESTRAL_URL`, `TIMESTRAL_API_KEY` and `TIMESTRAL_MODEL` in the console environment to use the team's inference service. The default local URL is http://127.0.0.1:8766.

In another terminal start the console.

```sh
site-radio-3d/operations/.venv/bin/python site-radio-3d/operations/server.py --port 8765
```

Open [the operations HUD](http://127.0.0.1:8765/). **Forecast monitor** shows medians and the 10th–90th percentile interval. A new alert pauses playback. **Review options in chat** opens the notification. Ask for clarification, click an approval or type `Approve 1` or `Dismiss`. A question goes to a model with zero tools. A valid approval enables only the selected simulator tool for one invocation. Advancing time expires the pending proposal. The local planner benchmark and the manual rover shift remain accessible separately.

## Phone approval

When an action waits for a person, the server phones the operator through Twilio. The agent states the situation, its recommendation, its reasoning and the hall model's 15-minute estimates, reads the options, and the operator answers by voice or keypad. The dashboard shows the same request, the call status and the options as buttons; it is the fallback when no phone is configured, nobody picks up or the call fails.

- **Supervised Mistral shift:** every pending proposal triggers one call. The options are the proposed actions and "dismiss". The answer goes through the supervisor exactly like a click on the dashboard, and the request closes when the proposal is decided, superseded or expires.
- **Local planner:** suspending 18 servers (`mettre_en_veille`) and the rover drive swap (`remplacer_disque`) are held, the shift pauses, and the operator chooses between the action, the best alternative that needs no approval and keeping the current policy. A declined action is not proposed again for one simulated hour. `SITE_RADIO_APPROVAL_TOOLS` replaces the list (comma-separated tool names; empty disables it).

With `MISTRAL_API_KEY` the call is a conversation: the operator can ask questions ("why not wait ten minutes?"), Mistral answers from the readings and forecasts, and nothing runs until the operator has clearly decided. Without the key the server recognises "yes", "no", an option name or its number.

With the key and `SITE_RADIO_PUBLIC_URL`, the voice is Mistral's too: Voxtral synthesizes what the agent says (`voxtral-mini-tts-3`) and transcribes the operator's recorded answers (`voxtral-mini-transcribe-3`); Twilio only carries the call. If synthesis fails, Twilio's voice takes over. `SITE_RADIO_VOICE` picks the voice (`voice_478` by default, `off` for Twilio's voice and recognition). `SITE_RADIO_LISTEN=twilio` keeps the Voxtral voice but lets Twilio's speech recognition listen, with no recording; a Twilio trial account needs this, because it drops recorded answers. `SITE_RADIO_TTS_MODEL` and `SITE_RADIO_STT_MODEL` change the models.

Copy the settings from [`.env.example`](.env.example) into `site-radio-3d/operations/.env`. Fill in the Twilio account SID, auth token, voice-enabled sender number and operator's number. Use international format for both phone numbers, including the leading `+` and country code. Keep the auth token in the local `.env` and restart the console after changing the settings.

Twilio must reach the server to read the script and deliver the answer. Open a tunnel to the local port, for example `ngrok http 8765`, and copy its HTTPS address into `SITE_RADIO_PUBLIC_URL`. The tunnel serves `/phone/prompt`, `/phone/answer`, `/phone/result` and `/phone/audio/…` for calls, plus the read-only `/phone/health` check. Webhooks need a valid Twilio signature; a trial account sends them unsigned, and they are then admitted on the account id plus the unguessable request token in the URL. While the tunnel is open, the dashboard's static pages are readable from the internet.

Without `SITE_RADIO_PUBLIC_URL` the call still happens: the agent reads its briefing and the options in Twilio's voice, then sends the operator to the dashboard. The script then travels through `twimlets.com`, a Twilio service, in the call URL.

On a call the agent speaks first and listens afterwards, so its own voice is never transcribed as an answer. Each operator turn is acknowledged at once ("One moment.") and the reply is fetched through `/phone/result`, because Twilio drops a call whose webhook takes 15 seconds; a transcription Twilio is unsure of is asked again instead of acted on. The server dials before the briefing audio is ready and synthesizes it while the phone rings.

The server sends Twilio only `To`, `From` and `Url`, the parameters a trial account accepts, and follows the call by polling the API. A trial account can only call verified numbers.

## Benchmark and traces

Under **Agent decision → This shift’s forecast scores**, MAE is scored against the historical observation when it becomes available, alongside persistence. The warning score counts +15-minute threshold hits, misses and false alarms for watched units that were below 30 °C when the forecast was issued. The paired neutral shift receives the same arrivals and stress events as the operator shift. Use **Download decision replay** to verify its outcomes offline.

```sh
python3 site-radio-3d/operations/backtest.py --replay /path/to/your-downloaded-report.json
python3 site-radio-3d/operations/backtest.py
```

The second command is the separate 100-seed local-planner benchmark. Rack power, admission delays, robot travel and intervention effects are simulated. CINECA air readings and Slurm submissions are recorded measurements. The HUD labels the archived Timestral-5M validation separately from scores earned during the current shift.

ClickHouse persists `site_observations`, `site_forecasts` and `site_events` under the ignored `runs/site-radio/clickhouse/` directory. Forecasts carry a model, issue time, simulated cutoff, horizon, session and trace ID. The decision ledger includes advisory text, the scoped approval, its outcome and held-out scores. Langfuse groups connected spans by trace and shift. The UI estimates Mistral cost from returned usage and the [standard API rates](https://docs.mistral.ai/inference/pricing).

## Conduire la simulation du réseau case14

L’accueil 3D représente une salle informatique et ses 12 baies. Le [poste de conduite case14](http://127.0.0.1:8765/case14/live) présente le réseau électrique de Grid2Op. Sa vue 3D et son schéma 2D utilisent les mêmes 14 postes et 20 liaisons. En 3D, fais glisser la carte pour examiner une liaison. Le schéma reste disponible sur les appareils sans WebGL.

Configure côté serveur les services du projet dans `site-radio-3d/operations/.env` ou dans l’environnement du processus :

- `MISTRAL_API_KEY` pour les recommandations et les questions de suivi dans le chat.
- `TIMESTRAL_URL` et `TIMESTRAL_API_KEY` pour les prévisions. Le mode « Sans Timestral » prolonge chaque dernière mesure de consommation et de production.
- `LANGFUSE_BASE_URL`, `LANGFUSE_PUBLIC_KEY` et `LANGFUSE_SECRET_KEY` pour tracer les calculs, les échanges avec Mistral Large 4 et la décision.
- `CLICKHOUSE_HOST`, `CLICKHOUSE_PORT`, `CLICKHOUSE_USER`, `CLICKHOUSE_PASSWORD` et `CLICKHOUSE_DATABASE`. Le serveur lit et inscrit les étapes d’un essai dans la table `grid_runs` déjà initialisée, avec les droits SQL `SELECT` et `INSERT`.

1. Choisis une des 20 lignes et une heure dans la timeline en bas. Le camion rejoint la ligne et attend la décision. L’éclairage suit l’heure sélectionnée et les deux calculs partent du même état à cette heure, pour deux heures de travaux. Pour le scénario de surcharge, choisis la **ligne 19 à 18 h**. Sur ce créneau, il s’agit de la ligne 9.
2. Repère L19, demandée pour les travaux, et L9, qui s’illumine à l’arrivée de la prévision. L’animation signale un dépassement prévu de la limite thermique. Les jauges indiquent le pourcentage de cette limite. Lis la recommandation de Mistral Large 4 ou demande « Quelle ligne risque de dépasser sa limite si on autorise les travaux ? ».
3. Clique sur **Repousser l’intervention** pour laisser la ligne en service, ou sur **Autoriser la coupure simulée** pour la retirer. Grid2Op déroule les 24 pas de cinq minutes, ou s’arrête plus tôt en cas de défaillance. Le résultat indique le nombre de manœuvres et le pic mesuré.
4. Pour présenter une intervention autorisée, sélectionne la **ligne 12**, au créneau de 6 h. Les traces Langfuse sont accessibles avec un compte du projet.

### Recevoir le briefing par téléphone dans Case 14

Renseigne les variables Twilio de [`.env.example`](.env.example) dans le fichier local `site-radio-3d/operations/.env`. Pour Case 14, `SITE_RADIO_PUBLIC_URL` doit être l’adresse HTTPS de rappel qui pointe vers le serveur du HUD. Le port du tunnel doit correspondre au port réel du serveur, par exemple `8768` pour la commande du README principal. Redémarre le serveur après avoir enregistré la configuration.

Une fois la recommandation Timestral disponible, clique sur **Call me** pour recevoir le briefing, ou lance la simulation avec **Run with phone call**. Mistral explique le risque du créneau choisi et répond aux questions. Tu peux décider pendant l’appel : dis « approve the outage » ou « postpone », ou appuie sur 1 ou 2, et Grid2Op simule ce choix immédiatement. Une question qui mentionne une option ne décide rien. Demande la prévision pour 30 minutes, une heure, 90 minutes ou deux heures (« what is the forecast for one hour? ») : l’agent lit le pic médian et prudent de cette partie du créneau, et le panneau **Predicted peak load** affiche les mêmes chiffres avec une étiquette `+1 h`. L’évaluation couvre deux heures au maximum. Les boutons de décision restent disponibles dans le HUD si l’appel échoue.

### Reprendre un enregistrement ClickHouse

Si un calcul aboutit pendant une panne d’archivage, le tableau de bord affiche ses mesures et signale la copie locale. Le bouton de reprise renvoie les événements en attente avec leurs identifiants d’origine. La prévision et la décision simulée ne sont exécutées qu’à la demande de l’opérateur.

Une erreur HTTP 401 indique que ClickHouse refuse les identifiants SQL. Après une réinitialisation dans ClickHouse Cloud, mets à jour `CLICKHOUSE_USER` et `CLICKHOUSE_PASSWORD` dans le fichier privé `.env.clickhouse.local` à la racine du dépôt. Le serveur lit ce fichier au démarrage. Les variables déjà définies dans l’environnement ou dans `site-radio-3d/operations/.env` ont priorité. Redémarre le serveur pour charger les nouvelles valeurs.

Les copies locales survivent au redémarrage dans `runs/power-grid/clickhouse/`. Depuis la racine du dépôt, avec les variables `CLICKHOUSE_*` chargées dans l’environnement, cette commande republie les fichiers conservés et affiche chaque UUID confirmé par la base. Elle peut être relancée après une interruption.

```sh
site-radio-3d/operations/.venv/bin/python -m benchmarks.power_grid.runs put runs/power-grid/clickhouse/
```

## Revoir les deux décisions de maintenance enregistrées

Le tableau de bord propose aussi un rejeu en lecture seule des deux demandes de maintenance enregistrées sur le réseau simulé Grid2Op. Le serveur lit les runs dans `default.grid_runs` et le navigateur reçoit les résultats de la décision. Les courbes de température de Site Radio appartiennent à sa simulation de centre de calcul.

Dans **ClickHouse Cloud → Connect → HTTPS**, récupère l’hôte et le port du service. Configure `CLICKHOUSE_HOST`, `CLICKHOUSE_PORT`, `CLICKHOUSE_USER`, `CLICKHOUSE_PASSWORD` et `CLICKHOUSE_DATABASE` dans l’environnement du serveur ou dans le fichier local ignoré `site-radio-3d/operations/.env`. Le compte SQL du rejeu a besoin de `SELECT` sur `default.grid_runs`. La démo de l’équipe utilise le port TLS 443.

1. Démarre le serveur avec la commande ci-dessus. Ouvre la [vue des runs enregistrés](http://127.0.0.1:8765/case14).
2. Sur la [ligne 19](http://127.0.0.1:8765/case14#ligne-19), compare le pic prévu par persistance au pic prévu avec Timestral, puis ouvre la trace de la décision de report.
3. Sélectionne la [ligne 12](http://127.0.0.1:8765/case14#ligne-12). Le run enregistré contient la validation humaine, une manœuvre et 24 pas de simulation. Dans sa trace Langfuse, ouvre `human-approval` puis `simulate-approved-outage`.

Connecte le navigateur au projet Langfuse de l’équipe avant la prise pour ouvrir les deux traces privées. Le rejeu utilise l’accord déjà enregistré.
