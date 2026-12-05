'use strict';

const byId = id => document.getElementById(id);
const anymal = ['Rondes d’ANYmal chez Digital Realty', 'https://www.anybotics.com/news/anymal-increases-data-center-security-at-digital-realty/'];
const cineca = ['Télémétrie de CINECA', 'https://zenodo.org/records/7589320'];
const thermal = {
  site: 'CINECA · MARCONI100', title: 'Retour d’air du climatiseur CDZ2', unit: '°C',
  threshold: 35, zone: 'heure de Bologne', action: 'Demander une thermographie',
  mission: 'Un robot d’inspection de type ANYmal peut photographier les échangeurs en infrarouge. Le technicien vérifie le circuit d’eau.',
  links: [cineca, ['Étude de l’incident', 'https://doi.org/10.1016/j.future.2025.108311'], anymal]
};
const episodes = {
  cooling: {...thermal, record: 'La boucle d’eau des échangeurs de portes arrière a subi une défaillance. Le retour d’air a dépassé 35 °C au cours du créneau de 16 h 30 à 16 h 35.'},
  control: {...thermal, record: 'Fenêtre témoin du 26 juillet. Sur les trente minutes masquées, toutes les mesures restent sous 27 °C.'},
  water: {
    site: 'NEW YORK · THE BATTERY', title: 'Niveau de l’eau près de Lower Manhattan', unit: 'm', threshold: 3.2, zone: 'UTC · référence verticale MLLW',
    action: 'Demander un contrôle visuel depuis une zone sèche',
    mission: 'L’opérateur peut demander à un robot caméra d’inspecter l’accès au local des pompes depuis un point sec. La mesure NOAA provient du port.',
    record: 'Pendant Sandy, le sous-sol du 75 Broad Street a été inondé et le pompage du carburant vers le groupe électrogène en toiture a été interrompu. Le marégraphe a mesuré 3,469 m à 23 h UTC.',
    links: [['Marégraphe NOAA', 'https://tidesandcurrents.noaa.gov/waterlevels.html?id=8518750&bdate=20121029&edate=20121030&units=metric&timezone=GMT&datum=MLLW'], ['Incident du 75 Broad Street', 'https://www.squarespace.com/press-coverage/2012-11-1-huge-customer-effort-keeps-flooded-nyc-data-center-running'], anymal]
  },
  disk: {
    site: 'BACKBLAZE · W300B0C2', title: 'Secteurs réalloués du disque', unit: 'secteurs', threshold: 2600, zone: 'relevé quotidien · SMART 5 brut',
    action: 'Demander la préparation du remplacement',
    mission: 'Le technicien confirme le disque et la redondance du stockage. Un robot de type Tianxun peut remplacer un disque dans une baie compatible.',
    record: 'Le compteur atteint 3 640 le lendemain, puis 5 448 le 26 décembre. Backblaze déclare le disque en panne le 30 décembre 2013.',
    links: [['Archive Backblaze 2013', 'https://f001.backblazeb2.com/file/Backblaze-Hard-Drive-Data/data_2013.zip'], ['Démonstration du robot Alibaba', 'https://www.youtube.com/watch?v=xYqtOX6GBvI']]
  }
};

let bag = [], current, revealed, approved;
const format = value => value.toLocaleString('fr-FR', {maximumFractionDigits: 2});
function drawEpisode() {
  if (!bag.length) {
    bag = Object.keys(episodes);
    for (let i = bag.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [bag[i], bag[j]] = [bag[j], bag[i]];
    }
    if (bag.at(-1) === current) [bag[0], bag[bag.length-1]] = [bag.at(-1), bag[0]];
  }
  current = bag.pop();
  revealed = approved = false;
  render();
}

function chart(data, spec) {
  const svg = byId('chart');
  svg.replaceChildren();
  svg.setAttribute('aria-label', spec.title + '. Historique et prévision à partir du ' + data.cut);
  function node(tag, attrs, content) {
    const n = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [k,v] of Object.entries(attrs)) n.setAttribute(k,v);
    if (content !== undefined) n.textContent = content;
    svg.append(n);
  }
  const n = data.history.length, h = data.p50.length, last = data.history.at(-1);
  const values = [...data.history, ...data.p10, ...data.p90, spec.threshold];
  if (revealed) values.push(...data.actual);
  const bottom = Math.min(...values), span = Math.max(...values) - bottom || 1;
  const x = i => 72 + 665 * i / (n + h - 1);
  const y = v => 175 - 140 * (v-bottom) / span;
  const points = (values, start) => values.map((v,i) => x(start+i) + ',' + y(v));
  function line(values, start, color, dash = '') {
    node('polyline',{points:points(values,start).join(' '),fill:'none',stroke:color,'stroke-width':3,'stroke-dasharray':dash});
  }
  node('line',{x1:72,x2:737,y1:y(spec.threshold),y2:y(spec.threshold),stroke:'#a4b4ac','stroke-dasharray':'3 3'});
  node('text',{x:5,y:y(spec.threshold)+4},format(spec.threshold));
  node('polygon',{points:[...points([last,...data.p90],n-1),...points([last,...data.p10],n-1).reverse()].join(' '),fill:'#f7e6be'});
  line(data.history,0,'#263f45'); line([last,...data.p50],n-1,'#975b00','5 4');
  if (revealed) line([last,...data.actual],n-1,'#008367');
  node('line',{x1:x(n-1),x2:x(n-1),y1:18,y2:185,stroke:'#6f8079','stroke-dasharray':'2 4'});
  node('text',{x:72,y:208},'Historique');
  node('text',{x:737,y:208,'text-anchor':'end'},data.stepMinutes===1440 ? '+3 jours' : '+' + h * data.stepMinutes + ' min');
}

function render() {
  const s = episodes[current], d = incidentSeries[current], last = d.history.at(-1);
  byId('title').textContent = s.title;
  byId('site').textContent = s.site;
  byId('clock').textContent = d.cut + ' · ' + s.zone + ' · Dernière mesure ' + format(last) + ' ' + s.unit;
  const crossed = d.p50.some(value => value >= s.threshold);
  byId('alert').textContent = 'Seuil de démo de ' + format(s.threshold) + ' ' + s.unit + '. ' + (crossed ? 'La médiane prévue le franchit.' : 'La médiane prévue reste sous le seuil.');
  byId('assignment').textContent = s.mission;
  byId('approve').textContent = approved ? 'Demande simulée enregistrée' : s.action;
  byId('approve').disabled = approved;
  byId('observed').hidden = byId('outcome').hidden = !revealed;
  byId('reveal').disabled = revealed;
  byId('record').textContent = revealed ? s.record : '';
  byId('score').textContent = revealed ? 'Erreur absolue moyenne sur cette fenêtre · Timestral ' + format(d.metricMAE) + ' ' + s.unit + ' · Dernière valeur reconduite ' + format(d.baselineMAE) + ' ' + s.unit + '.' : '';
  const sources = byId('sources');
  sources.replaceChildren();
  if (revealed) s.links.forEach(([label,url],i) => {
    const a = document.createElement('a'); a.href = url; a.textContent = label;
    if (i) sources.append(' · ');
    sources.append(a);
  });
  chart(d,s);
}
byId('draw').onclick = drawEpisode;
byId('reveal').onclick = () => { revealed = true; render(); };
byId('approve').onclick = () => { approved = true; render(); };
drawEpisode();
