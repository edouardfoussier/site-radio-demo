'use strict';
const el = id => document.getElementById(id);
let session, current, running=false, busy=false, timer;
let pollTimer, polling=false, waiting=false, approvalShown;
const pending=()=>current?.approval?.status==='pending';
// A local-planner approval holds the shift; a supervised proposal expires when the shift moves on.
const holding=()=>pending()&&current.approval.blocking;
let mistralReady = false;
let replyDraft = null;
let manualShift, autoShift, missionActive=false, missionSession;
const fmt=(n,d=1)=>Number(n).toLocaleString('en-US',{maximumFractionDigits:d});
function name(tool) {
  const rack=tool.match(/^(shutdown|start)_rack_(\d+)$/);
  if(rack){const i=Number(rack[2])-1;return (rack[1]==='shutdown'?'Shut down ':'Power on ')+rackName(i);}
  const match=tool.match(/^(devier|inspecter)_cdz(\d)$/);
  if(match)return (match[1]==='devier'?'Divert new jobs away from CDZ':'Inspect CDZ')+match[2];
  return {
    mettre_en_veille:'Suspend 18 servers',reveiller_serveurs:'Wake 18 servers',maintenir:'Keep current policy',limiter_50:'Limit admissions to 50%',
    admission_normale:'Resume normal admissions',basculer_stockage:'Fail over storage traffic',
    remplacer_disque:'Dispatch rover to replace drive',reconstruire_replica:'Rebuild the replica'
  }[tool]||tool;
}
function displayActions(text){
  return text.replace(/\b[a-z]+(?:_[a-z0-9]+)+\b|\bmaintenir\b/g,name);
}
function item(tag,text,parent){const n=document.createElement(tag);n.textContent=text;parent.append(n);return n;}
function rows(id, values){const root=el(id);root.replaceChildren();for(const row of values){const tr=item('tr','',root);for(const v of row)item('td',v,tr);}}
function renderStorage(disk) {
  el('storage').hidden = !disk;
  if (!disk) return;
  const {rack, phase, ticket, elapsed} = disk;
  const motion = {
    failed:'The flagged drive tray needs service.',
    isolated:'Drive isolated. The failed tray is still in the rack.',
    installed:'New drive detected. The replica is ready to rebuild.',
    rebuild:'Copying data to the replacement drive.',
    healthy:'Rebuild complete. All three replicas are available.'
  };
  const swapStage = ['The rover is heading to the rack.','The arm is removing the failed tray.','The arm is inserting the replacement drive.'];
  el('rack-title').textContent = 'Storage rack S'+rack;
  el('disk-service').textContent = phase==='failed' ? 'Service · awaiting failover' : phase==='healthy' ? 'Service · normal traffic' : 'Service · healthy replicas are serving traffic';
  el('disk-redundancy').textContent = 'Redundancy · '+(phase==='healthy'?'3 of 3':'2 of 3');
  el('disk-motion').textContent = phase==='swap' ? swapStage[Math.floor(elapsed/5)] : motion[phase];
  el('rack-scene').dataset.phase = phase==='swap' ? ['approach','extract','insert'][Math.floor(elapsed/5)] : phase;
  el('disk-ticket').textContent = 'Backblaze record · '+ticket.date+' · drive '+ticket.serial+' · '+fmt(ticket.smart5,0)+' reallocated sectors · failure reported';
}
function render(data){
  current=data;const s=data.state;
  window.hallView?.update(s);
  renderHud(data);
  renderPilot(data);
  el('mission-hud').textContent=s.storage?.phase==='swap'?'Rover servicing rack S'+s.storage.rack:name(data.latest.name)+(s.robot?' · Inspecting CDZ'+(s.robot[0]+1):'');
  const panel=el('signals');panel.replaceChildren();
  const feeds=s.meter?.signals||[];
  for(const f of feeds){
    const card=item('div','',panel);card.className='signal';
    item('small',f.title,card);item('strong',fmt(f.value)+' '+f.unit,card);
    const horizon=f.minutes===1440?'24 h':f.minutes===60?'1 h':'15 min';
    item('span','Forecast in '+horizon+' · '+fmt(f.prediction)+' '+f.unit,card);
    item('small',f.time.slice(0,16).replace('T',' ')+' · '+f.id,card);
    item('small','Reserved throughput · '+fmt(f.reserve)+'%',card);
  }
  el('feed-test').textContent=feeds.map(f=>f.title+' · '+fmt(f.mae[0],2)+' '+f.unit+' (persistence '+fmt(f.mae[1],2)+', '+f.n+' windows)').join(' / ')||'No active Chronos feeds.';

  el('clock').textContent=s.time.slice(0,16).replace('T',' · ')+' · Bologna';
  el('status').textContent=(data.mode==='manual'?'Manual':data.mode==='local'?'Local':'Mistral')+' · #'+data.seed+' · '+data.remaining*5+'m left';
  el('subtitle').textContent='Admission '+Math.round(s.rate*100)+'% · '+(s.away<0?'distributed across six zones':'new jobs diverted away from CDZ'+(s.away+1));
  el('zones').replaceChildren();s.temperatures.forEach((v,i)=>{
    const card=item('div','',el('zones'));card.className='zone'+(v>=30?' hot':'');
    item('b','CDZ'+(i+1),card);item('strong',fmt(v)+' °C',card);item('small',(data.supervision && s.live_forecast?.zone!==i+1 ? 'Persistence' : '15-minute forecast')+' · '+fmt(s.forecast[i])+' °C',card);
    if(s.robot && s.robot[0]===i)item('small','Rover en route',card);
    if(s.samples[i])item('small','Supply air · '+fmt(s.samples[i][1])+' °C · '+(s.tick-s.samples[i][0])*5+' min ago',card);
  });
  const stats=el('stats');stats.replaceChildren();
  const robot = s.storage?.phase==='swap' ? 'Replacing drive in rack S'+s.storage.rack : s.robot?'Heading to CDZ'+(s.robot[0]+1):'Available';
  for(const [k,v] of [['Historical submissions / 5 min',s.arrivals],['Simulated transfer / 5 min',data.transfer],['Queue',s.queue],['Capacity / 5 min',s.capacity],['Outdoor air',fmt(s.outside)+' °C'],['Robot',robot]])item('b',v,item('span',k,stats));
  const l=data.latest;el('trigger').textContent=l.time.slice(11,16)+' · '+l.events.join(' · ');el('choice').textContent=name(l.name);el('reason').textContent=displayActions(l.reason);
  el('trace-id').hidden = !l.trace_id;
  el('trace-id').textContent = l.trace_id ? 'Langfuse trace · ' + l.trace_id : '';
  renderChat(data);
  el('open-chat').textContent='Chat';
  renderForecast(data);
  el('action-kind').textContent = l.name==='remplacer_disque' ? 'Physical intervention' : l.name.startsWith('inspecter') ? 'On-site inspection' : l.name==='maintenir' || !l.choices.some(c=>c.tool===l.name) ? '' : 'Software adjustment';
  renderStorage(s.storage);
  rows('options',l.choices.map(c=>[name(c.tool),fmt(c.peak)+' °C',fmt(c.kw)+' kW',c.queue,fmt(c.score,2)]));
  rows('impact',data.impacts.map((r,i)=>[i?'Baseline':'Agent',...r.map(v=>fmt(v))]));
  el('log').replaceChildren();for(const msg of data.logs.slice().reverse())item('li',displayActions(msg),el('log'));
  const b=data.backtest;
  renderApproval(data);
  el('backtest').textContent='15-minute forecasts for July 28–30. Mean absolute error is shown for the model and the persistence baseline, respectively. Return air ('+fmt(b.temperature.n,0)+' readings) · '+fmt(b.temperature.model,2)+' / '+fmt(b.temperature.persistence,2)+' °C. Arrivals ('+fmt(b.arrivals.n,0)+' windows) · '+fmt(b.arrivals.model,1)+' / '+fmt(b.arrivals.persistence,1)+' jobs.';
}
function canMessage() {
  return mistralReady && current?.remaining > 0 && current.mode === 'mistral' && !!current.supervision?.forecast;
}
function controls(){const hold=holding();for(const b of el('approval-options').children)b.disabled=busy;document.querySelectorAll('.chat-options button,#retry-monitor').forEach(b=>b.disabled=busy);el('agent-send').disabled=busy||!canMessage();el('agent-message').disabled=!canMessage();el('pilot').disabled=busy||!current;el('new').disabled=busy;el('step').disabled=el('run').disabled=busy||hold||!current?.remaining||!!current.supervision?.error;el('run').textContent=running?'Pause':'Play';}
async function request(start, modeOverride){
  if(busy)return;
  busy=true;controls();
  try{
    const body=start?{mode:modeOverride || el('mode').value,incident:!!el('start').value,stress:!!el('stress').value,disk:el('disk').value,seed:el('seed').value||null,sources:[...document.querySelectorAll('input[name=feed]:checked')].map(n=>n.value)}:{id:session,tick:current.state.tick};
    const r=await fetch(start?'/start':'/step',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    if(!r.ok)throw Error('HTTP '+r.status);
    const data=await r.json();if(start){session=data.id;el('agent-message').value='';el('agent-status').textContent='';if(el('drawer').open)el('drawer').close();}render(data);
    if(start)sessionStorage.setItem('site-radio-session',session);
    if(data.supervision)await monitor();
    if(!data.remaining)running=false;
  }catch(e){running=false;el('status').textContent='Simulation interrupted · '+e.message;}
  finally{busy=false;controls();if(running&&!holding())timer=setTimeout(()=>request(false),1100);}
}
el('new').onclick=()=>{clearTimeout(timer);running=false;request(true,current?.mode==='manual'?'manual':undefined);};
// Human approval: the server holds the shift while the operator answers the phone or decides here.
const postJson=(path,body)=>fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
function callLine(call){
  const to=call?.to||'the operator', status=call?.status||'off';
  return ({
    off:'Phone not configured — decide here',queued:'Calling '+to+' — connecting…',initiated:'Calling '+to+' — dialing…',
    ringing:'Calling '+to+' — ringing…','in-progress':'Call in progress — the agent is briefing the operator',
    completed:'Call ended without a decision — decide here',busy:'Line busy — decide here','no-answer':'No answer — decide here',
    failed:'Call failed — decide here',canceled:'Call canceled — decide here'
  }[status]||'Phone status · '+status)+(call?.error?' · '+call.error:'');
}
function resume(){if(running&&!busy&&!holding()){clearTimeout(timer);timer=setTimeout(()=>request(false),600);}}
function renderApproval(data){
  const a=data.approval?.status==='pending'?data.approval:null;
  el('approval-panel').hidden=!a;
  clearTimeout(pollTimer);
  if(!a){approvalShown=null;if(waiting){waiting=false;controls();resume();}return;}
  waiting=true;clearTimeout(timer);
  el('status').textContent='Waiting for operator approval · '+name(a.proposed);
  el('approval-call').textContent=callLine(a.call);
  el('approval-call').dataset.state=['queued','initiated','ringing','in-progress'].includes(a.call?.status)?'live':'idle';
  const key=session+':'+a.tick+':'+a.proposed;
  if(key!==approvalShown){
    approvalShown=key;
    el('approval-action').textContent=name(a.proposed);
    el('approval-reason').textContent=displayActions(a.reason||'');
    el('approval-events').textContent=a.time.slice(11,16)+' · '+(a.events||[]).join(' · ');
    el('approval-error').textContent='';
    const root=el('approval-options');root.replaceChildren();
    for(const o of a.options){
      const b=item('button','',root);b.type='button';if(o.recommended)b.className='recommended';
      item('strong',o.key+' · '+name(o.tool)+(o.recommended?' · recommended':''),b);
      if(o.detail)item('small',displayActions(o.detail),b);
      b.onclick=()=>approve(o.key);
    }
  }
  controls();
  pollTimer=setTimeout(pollApproval,1500);
}
async function pollApproval(){
  if(polling||!pending())return;
  polling=true;
  const sid=session;let shown=false;
  try{
    if(!busy){const r=await postJson('/state',{id:sid});if(r.ok){const data=await r.json();if(sid===session&&!busy){render(data);shown=true;}}}
  }catch{}
  finally{
    polling=false;
    if(!shown&&pending()){clearTimeout(pollTimer);pollTimer=setTimeout(pollApproval,1500);}
  }
}
async function approve(key){
  if(busy||!pending())return;
  busy=true;controls();el('approval-error').textContent='';
  try{
    const r=await postJson('/approve',{id:session,tick:current.state.tick,key});
    const data=await r.json();
    if(r.ok||r.status===409)render(data);
    else throw Error(data.error||'HTTP '+r.status);
  }catch(e){el('approval-error').textContent='Decision not recorded · '+e.message;}
  finally{busy=false;controls();resume();}
}
el('step').onclick=()=>{clearTimeout(timer);running=false;request(false);};
el('run').onclick=()=>{running=!running;clearTimeout(timer);controls();if(running&&!busy)request(false);};
async function post(path, body, onText) {
  const headers = {'Content-Type':'application/json'};
  if(onText) headers.Accept='application/x-ndjson';
  const response = await fetch(path, {method:'POST', headers, body:JSON.stringify(body)});
  let status=response.status, data;
  if(response.headers.get('Content-Type')?.startsWith('application/x-ndjson')){
    const reader=response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer='';
    try {
      while(true){
        const {value,done}=await reader.read();
        if(done)break;
        buffer+=value;
        const lines=buffer.split('\n');
        buffer=lines.pop();
        for(const line of lines){
          const event=JSON.parse(line);
          if(event.type==='text')onText?.(event.text);
          if(event.type==='result'){status=event.status;data=event.data;}
        }
      }
    } finally {reader.releaseLock();}
    if(data===undefined)throw Error('The reply stream ended before confirmation.');
  } else {
    data=await response.json();
  }
  if (status === 409) {
    if(data.state)render(data);
    throw Error(data.error || 'The shift state changed. Review the current options.');
  }
  if (status >= 400) {
    if(data.view)render(data.view);
    throw Error(data.error || 'Request failed · '+status);
  }
  return data;
}
async function postAdvisory(path, body) {
  const notification=path==='/monitor';
  try{
    return await post(path,body,text=>{
      replyDraft={text,notification};
      renderReplyDraft();
      if(notification)el('notification').textContent=text;
    });
  } finally {
    replyDraft=null;
    el('chat-draft')?.remove();
    el('chat-empty').hidden=!!current?.chat.length;
    if(notification && current)renderForecast(current);
  }
}
async function monitor(){
  const previous = current.chat.length;
  const data = await postAdvisory('/monitor',{id:session,tick:current.state.tick});
  render(data);
  if(data.supervision.error || data.chat.length>previous)running=false;
}
el('retry-monitor').onclick=async()=>{
  if(busy)return;
  busy=true;controls();
  try{await monitor();}catch(e){el('notification').textContent=e.message;}
  finally{busy=false;controls();}
};
(async()=>{
  const cfg=await (await fetch('/config')).json();
  mistralReady=cfg.mistral;
  if(mistralReady){el('mode').add(new Option(cfg.model+' · operator approval','mistral'));el('mode').value='mistral';}
  const prior=sessionStorage.getItem('site-radio-session');
  if(prior){
    const res=await fetch('/state',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:prior})});
    if(res.ok){
      session=prior;render(await res.json());controls();
      if(current.supervision?.status==='Waiting for forecast')await el('retry-monitor').onclick();
      return;
    }
  }
  await request(true);
})().catch(e=>{el('status').textContent=e.message;});

function renderForecast(data){
  const m=data.supervision;
  el('deck').classList.toggle('supervised',!!m);
  el('forecast-hud').hidden=el('live-benchmark').hidden=!m;
  if(!m)return;
  const fc=m.forecast, panel=el('forecast-values');panel.replaceChildren();
  if(fc){
    for(const [key,points] of Object.entries(fc.signals)){
      const p=points.at(-1), unit=key==='arrivals'?'jobs':'°C';
      const row=item('div','',panel);row.className='forecast-value';
      item('span',key==='arrivals'?'Job arrivals':key+' return air',row);
      item('b',fmt(p.q50)+' '+unit,row);
      const digits=key==='arrivals'?1:2;
      const interval=fmt(p.q10,digits)+'–'+fmt(p.q90,digits);
      row.title='10th–90th percentile: '+interval+' '+unit;
      item('small',interval,row);
    }
  }
  el('forecast-caption').textContent=fc?fc.model+' · ClickHouse · median [P10–P90]':'CINECA replay · '+m.status;
  const notice=data.chat.findLast(x=>x.notification);
  const currentAlert=notice?.time===data.state.time && (!notice.proposal || notice.proposal.status==='pending');
  el('notification').textContent=m.error || (currentAlert?notice.text:m.status);
  el('review-alert').hidden=!notice&&!m.proposal;
  el('review-alert').textContent=m.proposal?'Review options in chat ↗':'Open shift chat ↗';
  el('open-chat').textContent=m.proposal?'Chat · 1 pending':'Chat';
  el('retry-monitor').hidden=!m.error;
  const count=m.scores.length;
  function mean(key, field){return fmt(m.scores.reduce((a,s)=>a+s[key][field],0)/count,2);}
  el('live-errors').textContent=count?count+' matured forecast windows · MAE, model / persistence: '+mean('temperature','error')+' / '+mean('temperature','persistence')+' °C; '+mean('arrivals','error')+' / '+mean('arrivals','persistence')+' jobs.':'Scores appear when 15 simulated minutes have elapsed.';
  const tally=kind=>m.scores.filter(s=>s.warning===kind).length;
  el('live-warning').textContent='15-minute upper-bound warnings · '+tally('hit')+' hits / '+tally('false_alarm')+' false alarms / '+tally('miss')+' misses.';
  el('usage').textContent='Mistral · '+(m.usage.input||0)+' input / '+(m.usage.output||0)+' output tokens'+(m.cost_usd!=null?' · estimated $'+m.cost_usd.toFixed(5):'')+' · Langfuse '+(m.traced?'configured':'unconfigured');
}

el('export-run').onclick=async()=>{
  try{
    const report=await post('/report',{id:session});
    const url=URL.createObjectURL(new Blob([JSON.stringify(report,null,2)],{type:'application/json'}));
    const a=document.createElement('a');a.href=url;a.download='site-radio-'+report.session+'.json';a.click();
    setTimeout(()=>URL.revokeObjectURL(url),2000);
  }catch(e){el('live-errors').textContent=e.message;}
};

async function resolveProposal(id,action){
  if(busy)return;
  clearTimeout(timer);running=false;busy=true;controls();
  el('agent-status').textContent=action==='dismiss'?'Dismissing…':'Applying your approved action…';
  try{
    render(await post('/decision',{id:session,tick:current.state.tick,proposal:id,action}));
    el('agent-status').textContent='';
  }catch(e){el('agent-status').textContent=e.message;}
  finally{busy=false;controls();}
}
function renderChat(data) {
  const messages=el('chat-messages');
  if(el('chat-panel').open){
    messages.replaceChildren();
    for(const entry of data.chat){
      const bubble=item('div','',messages);bubble.className=entry.speaker==='You'?'chat-you':'chat-reply';
      item('strong',(entry.notification?'Forecast alert · ':entry.speaker+' · ')+entry.time.slice(11,16),bubble);
      item('p',entry.text,bubble);
      const p=entry.proposal;
      if(p?.status==='pending'){
        const actions=item('div','',bubble);actions.className='chat-options';
        p.actions.forEach((action,i)=>{
          const btn=item('button','Approve '+(i+1)+' · '+name(action),actions);
          btn.onclick=()=>resolveProposal(p.id,action);btn.disabled=busy;
        });
        const dismiss=item('button','Dismiss',actions);dismiss.onclick=()=>resolveProposal(p.id,'dismiss');dismiss.disabled=busy;
      }else if(p)item('small',p.status,bubble);
    }
    el('chat-thread').scrollTop=data.chat.length>1?el('chat-thread').scrollHeight:0;
    renderReplyDraft();
  }
  el('chat-empty').hidden=!!data.chat.length || !!replyDraft;
  el('agent-help').textContent=!mistralReady?'Set MISTRAL_API_KEY in operations/.env and restart.':
    data.mode!=='mistral'?'Select the supervised Mistral shift in Settings.':
    !data.remaining?'Shift ended.':data.supervision?.proposal?'Ask a question, type “Approve 1”, or dismiss the alert.':'';
}
function renderReplyDraft(){
  if(!replyDraft || !el('chat-panel').open)return;
  let bubble=el('chat-draft');
  if(!bubble){
    bubble=item('div','',el('chat-messages'));
    bubble.id='chat-draft';
    bubble.className='chat-reply';
    item('strong',replyDraft.notification?'Forecast alert':'Mistral',bubble);
    item('p','',bubble);
    el('chat-empty').hidden=true;
  }
  bubble.querySelector('p').textContent=replyDraft.text;
  el('chat-thread').scrollTop=el('chat-thread').scrollHeight;
}
el('review-alert').onclick=()=>el('open-chat').click();
el('open-chat').onclick = () => {
  clearTimeout(timer);
  running = false;
  controls();
  el('chat-panel').showModal();
  if (current) renderChat(current);
  if (canMessage()) el('agent-message').focus();
};
el('close-chat').onclick = () => el('chat-panel').close();
el('agent-message').onkeydown = event => {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    el('agent-form').requestSubmit();
  }
};

el('agent-form').onsubmit = async event => {
  event.preventDefault();
  const field = el('agent-message');
  const message = field.value.trim();
  if (busy || !message || !canMessage()) return;
  clearTimeout(timer);
  running = false;
  busy = true;
  controls();
  el('agent-status').textContent = 'Mistral is processing your message…';
  try {
    const data = await postAdvisory('/agent', {
      id:session,tick:current.state.tick,proposal:current.supervision?.proposal?.id,message
    });
    render(data);
    if (data.latest.name === 'No action taken') throw new Error(data.latest.reason);
    if(field.value.trim()===message)field.value='';
    el('agent-status').textContent = '';
  } catch (error) {
    el('agent-status').textContent = error.message;
  } finally {
    busy = false;
    controls();
  }
};

function openDrawer(settings){
  el('settings').hidden=!settings;
  el('details').hidden=settings;
  el('drawer-title').textContent=settings?'Settings':'Operations';
  if(!el('drawer').open)el('drawer').showModal();
  el('drawer').scrollTop=0;
}
el('open-settings').onclick=()=>openDrawer(true);
el('open-details').onclick=()=>openDrawer(false);
el('close-drawer').onclick=()=>el('drawer').close();
el('drawer').addEventListener('click',e=>{if(e.target===el('drawer') && e.clientX<el('drawer').getBoundingClientRect().left)el('drawer').close();});
el('fullscreen').onclick=async()=>{
  try{
    if(document.fullscreenElement)await document.exitFullscreen();
    else await document.documentElement.requestFullscreen();
  }catch{el('status').textContent='Browser full screen unavailable · immersive view active';}
};
document.addEventListener('fullscreenchange',()=>el('fullscreen').setAttribute('aria-label',document.fullscreenElement?'Exit full screen':'Full screen'));
const historySamples=[];
function sparkline(id,key,color){
  const c=el(id),w=c.clientWidth,h=c.clientHeight;
  if(!w||!h)return;
  c.width=w*2;c.height=h*2;
  const ctx=c.getContext('2d');ctx.scale(2,2);
  const a=historySamples.map(x=>x[key]),lo=Math.min(...a),hi=Math.max(...a);
  ctx.strokeStyle=color;ctx.fillStyle=color;ctx.lineWidth=1.6;ctx.beginPath();
  const x=i=>w-3-(a.length-1-i)*(w-6)/23;
  const y=v=>h-3-(v-lo)*(h-6)/(hi-lo||1);
  a.forEach((v,i)=>{if(i)ctx.lineTo(x(i),y(v));else ctx.moveTo(x(i),y(v));});ctx.stroke();
  ctx.beginPath();ctx.arc(x(a.length-1),y(a.at(-1)),2,0,Math.PI*2);ctx.fill();
}
function renderHud(data){
  const s=data.state;
  if(data.id)historySamples.length=0;
  if(historySamples.at(-1)?.tick!==s.tick)historySamples.push({tick:s.tick,kw:s.power,temp:Math.max(...s.temperatures)});
  if(historySamples.length>24)historySamples.shift();
  const maxTemp=Math.max(...s.temperatures),hottest=s.temperatures.indexOf(maxTemp)+1;
  el('kw-val').textContent=fmt(s.power);el('temp-val').textContent=fmt(maxTemp);el('hosts-val').textContent=s.online;el('queue-val').textContent=fmt(s.queue,0);
  el('energy-meta').textContent=fmt(s.energy)+' kWh · pk '+fmt(s.peak_kw)+' kW';
  el('power-tile').classList.toggle('alarm',s.power>=s.power_limit);
  el('power-label').textContent=s.power>=s.power_limit?'Power spike':'Power';
  el('temp-meta').textContent='CDZ'+hottest+' · out '+fmt(s.outside)+' °C';
  el('hosts-meta').textContent=s.busy+' busy · '+((s.installed??s.total)-s.online)+' offline';
  el('installed').textContent=' / '+(s.installed??s.total);
  const strip=el('host-strip');strip.replaceChildren();
  for(let i=0;i<18;i++)item('i','',strip).className=i*6<s.busy?'busy':i*6<s.online?'idle':'off';
  el('agent-meta').textContent=s.pending?(s.pending>0?'Waking':'Suspending')+' 18 servers next step':data.latest.events.join(' · ');
  el('progress').style.width=(100-data.remaining/48*100)+'%';
  sparkline('kw-plot','kw','#8cdbed');sparkline('temp-plot','temp','#f4be82');
}

const pilotLabels={visit:'Go to destination',replace:'Swap failed bay',add_bay:'Fetch & install bay',inspect:'Inspect rack and supply air',load:'Load spare bay',unload:'Unload bay at depot',on:'Power on 1 bay',off:'Power off 1 bay',drain:'Power off all bays',install:'Install bay in rack',remove:'Remove bay from rack',repair:'Repair bay fault',fan_on:'Turn on ventilation',fan_off:'Turn off ventilation'};
function renderPilot(data){
  const r=data.state.manual;
  const panel=el('pilot-panel');
  panel.hidden=!r;el('deck').classList.toggle('manual',!!r);
  el('pilot').setAttribute('aria-pressed',String(!!r));
  el('pilot').textContent=r?'Return to agent':'Control rover';
  if(!r)return;
  renderOrders(r);
  el('pilot-location').textContent=r.target!=null?rackName(r.target):r.x===0?'Bay depot':'Main aisle · bay '+r.x;
  const cargo=r.cargo==='failed'?'failed bay':r.cargo==='new'?'spare bay':'empty';
  el('pilot-inventory').textContent='Depot stock · '+r.stock+' · Scrap · '+r.scrap+' · Cargo · '+cargo;
  el('pilot-sides').hidden=r.target==null;
  panel.querySelectorAll('.directions button').forEach(b=>b.disabled=busy&&missionActive||!data.remaining||!r.moves.includes(b.dataset.cmd));
  panel.querySelectorAll('#pilot-sides button').forEach((b,i)=>b.setAttribute('aria-pressed',String(i===r.side)));
  const rack=r.racks[r.target],fault=r.racks.findIndex(b=>b.condition==='failed');
  const rackDesc=rack?(rack.condition==='failed'?'Bay fault · '+rack.online+'/'+rack.installed+' online':rack.installed?rack.online+'/'+rack.installed+' bays online ('+rack.installed+'/9 slots)':'All 9 rack slots open'):'';
  el('pilot-equipment').textContent=rack?(rackDesc+' · ventilation '+(r.fans[r.zone]?'on':'off')):(fault>=0?'Bay fault · '+rackName(fault):'Use the arrow keys or WASD to drive.');
  el('pilot-tools').replaceChildren();
  r.actions.forEach(cmd=>{const b=item('button',pilotLabels[cmd],el('pilot-tools'));b.dataset.cmd=cmd;b.disabled=!data.remaining;});
  el('pilot-result').textContent=r.message;
}
el('pilot').onclick=async()=>{
  if(busy||!current)return;
  clearTimeout(timer);running=false;
  const manual=current.mode==='manual';
  if(manual)manualShift={session,current};else autoShift={session,current};
  const shift=manual?autoShift:manualShift;
  if(shift){session=shift.session;historySamples.length=0;render(shift.current);controls();}
  else await request(true,manual?'local':'manual');
};
const rackName=n=>'CDZ'+(Math.floor(n/2)+1)+' · Rack '+(n%2?'B':'A');
const destinationName=n=>n<0?'Bay depot':rackName(n);

function renderOrders(r){
  const destination=el('mission-target'), action=el('mission-action');
  if(missionSession!==session){
    missionSession=session;
    el('mission-status').textContent='';
    destination.replaceChildren();
    for(let i=-1;i<12;i++)destination.add(new Option(destinationName(i),i));
    destination.value=r.racks.findIndex(rack=>rack.condition==='failed');
    action.replaceChildren();
  }
  for(const opt of destination.options){
    const rack=r.racks[Number(opt.value)];
    const tag=rack?.condition==='failed'?' · fault':rack&&rack.installed<9?' · '+rack.installed+'/9 bays':'';
    opt.textContent=destinationName(Number(opt.value))+tag;
  }
  const target=Number(destination.value), prev=action.value;
  const actions=[...(target<0?r.depot_actions:r.destinations[target])];
  const rack=r.racks[target];
  if(rack?.condition==='failed'){
    if(!r.cargo&&r.stock&&current.remaining>=4)actions.unshift('replace');
    actions.unshift('repair');
  }else if(rack&&rack.installed<9&&!r.cargo&&r.stock&&current.remaining>=2){
    actions.unshift('add_bay');
  }
  actions.push('visit');
  action.replaceChildren(...[...new Set(actions)].map(cmd=>new Option(pilotLabels[cmd],cmd)));
  if(actions.includes(prev))action.value=prev;
  [destination,action,el('dispatch')].forEach(b=>b.disabled=missionActive||!current.remaining);
}
el('mission-target').onchange=()=>{
  el('mission-status').textContent='';
  el('mission-action').replaceChildren();
  renderOrders(current.state.manual);
};
document.querySelector('#hall-pins').onclick=e=>{
  if(!current?.state.manual||busy||!e.target.dataset.zone)return;
  const zone=Number(e.target.dataset.zone);
  const a=zone*2;
  el('mission-target').value=current.state.manual.racks[a+1].condition==='failed'?a+1:a;
  el('mission-target').onchange();
};

async function sendCommand(command){
  const r=await fetch('/rover',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:session,tick:current.state.tick,rev:current.state.manual.rev,command})});
  const result=await r.json();
  if(r.status===409){render(result);throw Error('State updated. Dispatch the command again.');}
  if(!r.ok)throw Error(result.error||'Command rejected');
  render(result);
}
const travelDelay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function goToTarget(target){
  const x=target<0?0:Math.floor(target/2)%3+1;
  const y=target<0?0:target<6?-1:1;
  const step=async cmd=>{await sendCommand(cmd);await travelDelay(430);};
  const pos=()=>current.state.manual;
  if(pos().y&&(pos().x!==x||pos().y!==y))await step(pos().y>0?'up':'down');
  while(pos().x!==x)await step(pos().x<x?'right':'left');
  if(pos().y!==y)await step(y<0?'up':'down');
  if(target>=0&&pos().side!==target%2)await step(target%2?'right_rack':'left_rack');
}
el('dispatch').onclick=async()=>{
  if(busy||!current?.state.manual||!current.remaining)return;
  const target=Number(el('mission-target').value), cmd=el('mission-action').value;
  const sequence=cmd==='replace'?[[target,'remove'],[-1,'unload'],[-1,'load'],[target,'install']]:cmd==='add_bay'?[[-1,'load'],[target,'install']]:[[target,cmd]];
  clearTimeout(timer);running=false;missionActive=true;busy=true;controls();renderOrders(current.state.manual);
  try{
    for(const [to,action] of sequence){
      el('mission-status').textContent='R1 → '+destinationName(to)+' · '+pilotLabels[action];
      await goToTarget(to);
      if(action!=='visit'){await travelDelay(320);await sendCommand(action);}
    }
    el('mission-status').textContent=cmd==='visit'?'R1 arrived · '+destinationName(target):pilotLabels[cmd]+' · complete';
  }catch(err){el('mission-status').textContent=err.message;}
  finally{missionActive=false;busy=false;renderPilot(current);controls();}
};
async function drive(command){
  if(busy||!current?.state.manual||!current.remaining)return;
  clearTimeout(timer);running=false;busy=true;controls();
  try{
    await sendCommand(command);
  }catch(e){el('pilot-result').textContent=e.message;}finally{busy=false;controls();}
}
el('pilot-panel').onclick=e=>{const b=e.target.closest('button[data-cmd]');if(b&&!b.disabled)drive(b.dataset.cmd);};
document.addEventListener('keydown',e=>{
  if(!current?.state.manual||e.target.closest('select,input,textarea')||el('drawer').open||e.altKey||e.ctrlKey||e.metaKey)return;
  const key={ArrowLeft:'left',ArrowRight:'right',ArrowUp:'up',ArrowDown:'down',q:'left',a:'left',d:'right',z:'up',w:'up',s:'down'}[e.key];
  if(key){e.preventDefault();if(!e.repeat&&current.state.manual.moves.includes(key))drive(key);}
});
