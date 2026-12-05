"""One five-minute control interval per tick. No future rows enter the decision API."""
from dataclasses import dataclass, field
import math
import random
import storage

LIMIT = 30.0  # exercise threshold on return air, not a server inlet limit
WINDOW = 48
HOSTS = 108
BANK = 18
POWER_LIMIT = 42.0

LABELS = {
    "maintenir": "Keep the current policy",
    "admission_normale": "Resume normal admissions",
    "limiter_50": "Limit admissions to 50%",
    "mettre_en_veille": "Suspend 18 idle servers at the next step",
    "reveiller_serveurs": "Wake 18 servers at the next step",
    **storage.TOOLS,
}
for i in range(1, 7):
    LABELS[f"devier_cdz{i}"] = f"Divert new jobs away from CDZ{i}"
    LABELS[f"inspecter_cdz{i}"] = f"Inspect CDZ{i} with the rover (10 minutes)"


for rack in range(12):
    label = f"CDZ{rack//2+1} rack {'AB'[rack%2]}"
    LABELS[f"shutdown_rack_{rack+1}"] = f"Shut down {label} (9 idle servers)"
    LABELS[f"start_rack_{rack+1}"] = f"Power on {label} (9 servers)"


def power_kw(online, busy):
    # Synthetic IT, cooling and auxiliaries, averaged over one five-minute step.
    return 3.0 + 1.25*(online*.13 + busy*.21 + (HOSTS-online)*.008)


@dataclass(frozen=True)
class Plan:
    rate: float = 1.0
    away: int = -1

@dataclass
class World:
    index: int
    end: int
    capacity: int
    online: int = HOSTS
    offline_racks: set = field(default_factory=set)
    pending: int = 0
    busy: int = 0
    nominal: int = 0
    energy: float = 0
    peak_kw: float = 0
    queue: int = 0
    offset: list = field(default_factory=lambda: [0.0]*6)
    plan: Plan = field(default_factory=Plan)
    mission: tuple | None = None
    disk: storage.Storage | None = None
    samples: dict = field(default_factory=dict)
    previous: set = field(default_factory=set)
    last_decision: int = -100
    served: int = 0
    queue_minutes: int = 0
    exposure: float = 0

def new_world(rows, seed, incident=False, stress=False):
    rng = random.Random(seed)
    if incident:
        ix = next(i for i,r in enumerate(rows) if r["time"].startswith("2021-07-28T15:00"))
    else:
        earliest = next(i for i,r in enumerate(rows) if r["time"][:10] >= "2021-07-28") if stress else 96
        ix = rng.randrange(earliest, len(rows)-WINDOW)
    nominal=rng.randrange(75,141)
    busy=min(HOSTS, math.ceil(rows[ix]["arrivals"]*HOSTS/nominal))
    return World(ix,ix+WINDOW,nominal,nominal=nominal,busy=busy,peak_kw=power_kw(HOSTS,busy))

def dispatch(queue, arrivals, capacity, plan, offset):
    available = queue + arrivals
    admitted = min(available, math.floor(capacity*plan.rate))
    ordinary = min(arrivals, capacity)
    if plan.away == -1:
        weights = [1/6]*6
    else:
        weights = [0 if i == plan.away else 1/5 for i in range(6)]
    # Only the difference from a neutral admission policy perturbs the measured trace.
    # This first-order thermal response and equal job weights are sandbox assumptions.
    delta = [0.70*prior + 0.065*(admitted*w - ordinary/6) for prior,w in zip(offset,weights)]
    return available-admitted, admitted, delta

def advance(w, row):
    w.online += w.pending
    w.pending = 0
    capacity = min(w.capacity, w.nominal*w.online//HOSTS)
    w.queue, admitted, w.offset = dispatch(w.queue,row["arrivals"],capacity,w.plan,w.offset)
    w.busy = min(w.online,math.ceil(admitted*HOSTS/w.nominal))
    kw = power_kw(w.online,w.busy)
    w.peak_kw = max(w.peak_kw,kw)
    w.energy += kw/12
    w.served += admitted
    w.queue_minutes += 5*w.queue
    w.exposure += 5*sum(max(0,t+d-LIMIT) for t,d in zip(row["ret"],w.offset))
    if w.mission and w.index >= w.mission[1]:
        zone = w.mission[0]
        w.samples[zone] = (w.index, row["supply"][zone])
        w.mission = None
        return f"Inspection complete at CDZ{zone+1} · supply air {row['supply'][zone]:.1f} °C (historical sensor reading)."

def observe(w, row):
    return dict(time=row["time"], tick=w.index, capacity=min(w.capacity,w.nominal*w.online//HOSTS), queue=w.queue,
                network_limit=w.capacity, nominal=w.nominal, online=w.online, total=HOSTS,
                busy=w.busy, pending=w.pending, power=round(power_kw(w.online,w.busy),2),
                peak_kw=round(w.peak_kw,2), energy=round(w.energy,2), power_limit=POWER_LIMIT,
                arrivals=row["arrivals"], forecast_arrivals=max(0,round(row["pred"][6])),
                background=row["ret"], offset=w.offset[:], temperatures=[round(t+d,2) for t,d in zip(row["ret"],w.offset)],
                forecast=row["pred"][:6], outside=row["outside"], compressor=row["compressor"],
                rate=w.plan.rate, away=w.plan.away, robot=w.mission,
                samples={str(k):v for k,v in w.samples.items()})

def triggers(s):
    flags=set()
    if s["power"]>=POWER_LIMIT: flags.add("hall power spike")
    if s["busy"] < .55*s["online"]: flags.add("servers underutilized")
    if s["online"] < HOSTS and s["queue"]+s["forecast_arrivals"] > s["capacity"]: flags.add("more compute capacity needed")
    disk = s.get("storage")
    if disk and disk["phase"] != "healthy":
        flags.add({
            "failed": "drive failure reported",
            "isolated": "service failed over, redundancy degraded",
            "swap": "physical intervention in progress",
            "installed": "replacement drive detected",
            "rebuild": "replica rebuilding",
        }[disk["phase"]])
    meter=s.get("meter")
    if meter and min(meter["limit"],meter["next_limit"]) < .8*meter["nominal"]:
        flags.add("reduced power headroom")
    for i,(current,future,off) in enumerate(zip(s["temperatures"],s["forecast"],s["offset"])):
        if max(current, future + off) >= LIMIT: flags.add(f"high return-air temperature in CDZ{i+1}")
    if max(s["arrivals"], s["forecast_arrivals"]) > s["capacity"]: flags.add("arrivals exceed capacity")
    if s["queue"] > s["capacity"]//2: flags.add("queue backlog")
    if s["outside"] >= 32: flags.add("high outdoor temperature")
    if sum(c>=95 for c in s["compressor"])>=2: flags.add("several compressors near 100%")
    return flags

def options(s):
    plans = {"maintenir":Plan(s["rate"],s["away"]), "admission_normale":Plan(), "limiter_50":Plan(.5)}
    plans.update({f"devier_cdz{i+1}":Plan(1,i) for i in range(6)})
    choices = dict(plans)
    if not s["pending"] and s["online"] >= 2*BANK and s["online"]-s["busy"] >= BANK:
        choices["mettre_en_veille"] = plans["maintenir"]
    if not s["pending"] and s["online"] + BANK <= HOSTS - 9*len(s.get("offline_racks", [])):
        choices["reveiller_serveurs"] = plans["maintenir"]
    if "rack_hosts" in s and not s["pending"]:
        for i, count in enumerate(s["rack_hosts"]):
            if count == 9 and sum(s["rack_hosts"][:i]) >= s["busy"] and s["online"] > 9:
                choices[f"shutdown_rack_{i+1}"] = plans["maintenir"]
            if i in s["offline_racks"]:
                choices[f"start_rack_{i+1}"] = plans["maintenir"]
    disk = s.get("storage")
    robot_busy = s["robot"] or disk and disk["phase"] == "swap"
    disk_tool = storage.available_tool(disk, robot_busy) if disk else None
    if disk_tool:
        choices[disk_tool] = plans["maintenir"]
    if not robot_busy:
        for i in range(6):
            if s["tick"] - s["samples"].get(str(i),(-100,0))[0] >= 6:
                choices[f"inspecter_cdz{i+1}"] = plans["maintenir"]
    result = []
    for name,p in choices.items():
        queue, offset = s["queue"], s["offset"][:]
        risk = waiting = 0
        peak = projected_kw = energy_cost = 0
        online=s["online"] + s["pending"]
        if name=="reveiller_serveurs": online+=BANK
        if name=="mettre_en_veille": online-=BANK
        if name.startswith("shutdown_rack_"): online-=9
        if name.startswith("start_rack_"): online+=9
        # Project from the present observation to the supplied +15 minute forecast.
        for step in (1,2,3):
            part = step/3
            arrivals = round(s["arrivals"]*(1-part) + s["forecast_arrivals"]*part)
            next_limit = s.get("meter",{}).get("next_limit",s["network_limit"])
            capacity = min(round(s["network_limit"]*(1-part) + next_limit*part), s["nominal"]*online//HOSTS)
            queue, admitted, offset = dispatch(queue,arrivals,capacity,p,offset)
            kw = power_kw(online,min(online,math.ceil(admitted*HOSTS/s["nominal"])))
            projected_kw=max(projected_kw,kw)
            energy_cost += kw*.03 + max(0,kw-POWER_LIMIT)*.4
            temperatures = [base*(1-part) + pred*part + d for base,pred,d in zip(s["background"],s["forecast"],offset)]
            peak=max(peak,max(temperatures))
            for i, temp in enumerate(temperatures):
                inspection = s["samples"].get(str(i))
                warm_supply = inspection and s["tick"]-inspection[0] <= 6 and inspection[1] >= 24
                risk += max(0,temp-LIMIT)**2 * (1.3 if warm_supply else 1)
            waiting += queue/s["capacity"]
        cost = risk + 2.5*waiting + energy_cost + (.08 if online!=s["online"] else 0)
        if p != plans["maintenir"]: cost += .12
        if name.startswith("inspecter"):
            z=int(name[-1])-1
            # Explicit utility of reducing uncertainty at a hot unit; inspection does not cool it.
            cost += .7 - min(3, max(0,s["temperatures"][z]-29) * .8)
        if disk and name != disk_tool:
            # Price one five-minute decision interval spent deferring the next recovery step.
            cost += storage.urgency(disk)
        result.append(dict(tool=name,score=round(cost,3),peak=round(peak,2),kw=round(projected_kw,2),queue=queue))
    return result

def execute(w, name, permitted):
    if name not in permitted: raise ValueError("Action unavailable")
    if name == "mettre_en_veille": w.pending=-BANK
    elif name == "reveiller_serveurs": w.pending=BANK
    elif name == "admission_normale": w.plan=Plan()
    elif name == "limiter_50": w.plan=Plan(.5)
    elif name.startswith("devier"): w.plan=Plan(1,int(name[-1])-1)
    elif name.startswith("inspecter"): w.mission=(int(name[-1])-1,w.index+2)
    elif name.startswith("shutdown_rack_"):
        w.offline_racks.add(int(name.rsplit("_", 1)[1])-1)
        w.online -= 9
    elif name.startswith("start_rack_"):
        w.offline_racks.remove(int(name.rsplit("_", 1)[1])-1)
        w.online += 9
    elif name in storage.TOOLS: storage.execute(w.disk, name, w.index)
