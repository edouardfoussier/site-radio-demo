"""Build the three Chronos overlays from HF rows responses (train, offset 0, length 1)."""
import argparse
import json
from datetime import datetime, timedelta
from pathlib import Path
import numpy as np
from timestral import TimestralForecaster

# Input file, column, replay year, native interval, conservative publication delay.
CONFIG = {
    "electricity_15min": ("meter-row","consumption_kW",2014,15,0),
    "ercot": ("ercot","target",2021,60,60),
    "monash_temperature_rain": ("monash_temperature_rain","t_mean",2016,1440,1440),
}

def extract(source, column, year, minutes, delay, model):
    record=json.loads(source.read_text())["rows"][0]
    assert not record["truncated_cells"]
    row=record["row"]
    ts=row["timestamp"]
    values=np.asarray(row[column],dtype=np.float32)
    first=datetime(year,7,25)-timedelta(days=2)
    last=datetime(year,7,31)+timedelta(days=1)
    indices=[i for i,t in enumerate(ts) if first.isoformat()<=t<=last.isoformat()]
    cal=values[max(0,indices[0]-max(60,7*1440//minutes)):indices[0]]
    forecast=[]
    for pos in range(0,len(indices),32):
        batch=np.stack([values[i-191:i+1] for i in indices[pos:pos+32]])
        forecast.extend(np.asarray(model.forecast(batch,prediction_length=1).median).reshape(-1).tolist())
    entries=[]
    for i,p in zip(indices,forecast):
        avail=datetime.fromisoformat(ts[i])+timedelta(minutes=delay)
        entries.append([avail.isoformat(),round(float(values[i]),4),round(p,4),ts[i]])
    pairs=[j for j in range(len(indices)-1) if f"{year}-07-25"<=entries[j][0]<f"{year}-07-31" and values[indices[j+1]]==values[indices[j+1]]]
    target=values[[indices[j+1] for j in pairs]]
    scores=[float(np.mean(np.abs(target-np.asarray(src)))) for src in ([forecast[j] for j in pairs],[values[indices[j]] for j in pairs])]
    return dict(id=row["id"],year=year,minutes=minutes,series=entries,q50=float(np.quantile(cal,.5)),q90=float(np.quantile(cal,.9)),mae=scores,n=len(pairs))

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("inputs",type=Path,help="Directory containing chronos-<input>.json from HF dataset-server rows")
    p.add_argument("weights")
    a=p.parse_args()
    model=TimestralForecaster.from_pretrained(a.weights)
    output={key:extract(a.inputs/f"chronos-{stem}.json",col,year,step,delay,model) for key,(stem,col,year,step,delay) in CONFIG.items()}
    for key,v in output.items(): print(key,v["mae"],v["n"])
    Path(__file__).with_name("meter.json").write_text(json.dumps(output,separators=(",",":"),allow_nan=False))
