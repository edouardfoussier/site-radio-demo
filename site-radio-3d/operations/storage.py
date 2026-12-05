"""Replay a real failure ticket in a simulated three-replica storage service."""
from dataclasses import dataclass

HISTORICAL_TICKET = {
    "serial": "W300B0C2",
    "date": "2013-12-30",
    "smart5": 5448,
    "failure": 1,
}

TOOLS = {
    "basculer_stockage": "Route requests to healthy replicas and isolate the drive.",
    "remplacer_disque": "Send the rover to the compatible rack to remove the failed tray and insert a spare.",
    "reconstruire_replica": "Rebuild the replica on the replacement drive.",
}

@dataclass
class Storage:
    rack: int
    phase: str = "failed"
    started: int | None = None

    def observe(self, tick):
        return dict(ticket=HISTORICAL_TICKET, rack=self.rack, phase=self.phase,
                    elapsed=0 if self.started is None else (tick-self.started)*5)

    def advance(self, tick):
        if self.phase == "swap" and tick-self.started >= 3:
            self.phase = "installed"
            return f"Rack S{self.rack} · failed tray removed and replacement drive detected."
        if self.phase == "rebuild" and tick-self.started >= 4:
            self.phase = "healthy"
            return f"Rack S{self.rack} · replica rebuilt. All three replicas are available."


def available_tool(storage, robot_busy):
    if storage["phase"] == "failed":
        return "basculer_stockage"
    if storage["phase"] == "isolated" and not robot_busy:
        return "remplacer_disque"
    if storage["phase"] == "installed":
        return "reconstruire_replica"


def urgency(storage):
    return {"failed": 7, "isolated": 3, "installed": 4}.get(storage["phase"], 0)


def execute(storage, tool, tick):
    storage.phase = {
        "basculer_stockage": "isolated",
        "remplacer_disque": "swap",
        "reconstruire_replica": "rebuild",
    }[tool]
    storage.started = tick
