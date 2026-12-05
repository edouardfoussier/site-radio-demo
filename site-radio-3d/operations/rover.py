"""A separate hands-on shift. Each rack cabinet holds up to nine server bays."""
from dataclasses import dataclass
import random


@dataclass
class Rack:
    condition: str = "ok"
    online: int = 9
    installed: int = 9


class Rover:
    def __init__(self, seed):
        self.x, self.y, self.side = 0, 0, 0
        self.racks = [Rack() for _ in range(12)]
        self.fault = random.Random(seed ^ 0xA13).randrange(12)
        self.racks[self.fault] = Rack("failed", 8, 9)
        self.fans = [True] * 6
        self.stock, self.scrap = 4, 0
        self.cargo = ""
        self.rev = 0
        self.message = "Spare server bays available at the depot."
        self.heat = [0.] * 6

    @property
    def zone(self):
        return None if self.y == 0 else self.x - 1 + (3 if self.y > 0 else 0)

    @property
    def target(self):
        return None if self.zone is None else 2 * self.zone + self.side

    def moves(self):
        choices = {}
        for name, dx, dy in (("left", -1, 0), ("right", 1, 0), ("up", 0, -1), ("down", 0, 1)):
            x, y = self.x + dx, self.y + dy
            if 0 <= x <= 3 and -1 <= y <= 1 and (y == 0 or x > 0) and (not dx or self.y == 0):
                choices[name] = (x, y)
        return choices

    def actions(self):
        return self.actions_at(self.target) if self.x == 0 or self.target is not None else []

    def actions_at(self, target):
        if target is None:
            if self.cargo:
                return ["unload"]
            return ["load"] if self.stock else []
        r = self.racks[target]
        actions = ["inspect", "fan_off" if self.fans[target // 2] else "fan_on"]
        if r.condition == "failed":
            actions.append("repair")
            if not self.cargo and r.installed > 0:
                actions.append("remove")
        else:
            if r.online < r.installed:
                actions.append("on")
            if r.online > 0:
                actions.extend(["off", "drain"])
            if r.installed < 9 and self.cargo == "new":
                actions.append("install")
            if r.installed > r.online and not self.cargo:
                actions.append("remove")
        return actions

    def command(self, cmd):
        if cmd in self.moves():
            self.x, self.y = self.moves()[cmd]
            self.message = "Destination reached."
        elif cmd in ("left_rack", "right_rack") and self.target is not None:
            self.side = int(cmd == "right_rack")
            self.message = "Rack selected."
        elif cmd in self.actions():
            r = self.racks[self.target] if self.target is not None else None
            if cmd == "load":
                self.stock -= 1
                self.cargo = "new"
            elif cmd == "unload":
                if self.cargo == "failed":
                    self.scrap += 1
                else:
                    self.stock += 1
                self.cargo = ""
            elif cmd == "install":
                r.installed += 1
                r.condition = "ok"
                self.cargo = ""
            elif cmd == "remove":
                if r.condition == "failed":
                    self.cargo = "failed"
                    r.installed -= 1
                    r.online = min(r.online, r.installed)
                    r.condition = "ok"
                else:
                    self.cargo = "new"
                    r.installed -= 1
            elif cmd == "repair":
                r.condition = "ok"
            elif cmd == "on":
                r.online += 1
            elif cmd == "off":
                r.online -= 1
            elif cmd == "drain":
                r.online = 0
            elif cmd in ("fan_on", "fan_off"):
                self.fans[self.zone] = (cmd == "fan_on")
            self.message = {
                "load": "Spare server bay loaded.",
                "unload": "Server bay unloaded at the depot.",
                "install": "Server bay installed in rack (powered off).",
                "remove": "Server bay removed and loaded onto the rover.",
                "inspect": "Inspection complete.",
                "repair": "Faulty bay repaired and ready.",
                "on": "One server bay powered on.",
                "off": "One server bay powered off at the end of the cycle.",
                "drain": "Rack bays powered off at the end of the cycle.",
                "fan_on": "Ventilation restarted.",
                "fan_off": "Ventilation stopped.",
            }[cmd]
            self.rev += 1
            return True
        else:
            raise ValueError("Command unavailable at this location.")
        self.rev += 1
        return False

    def online(self):
        return sum(r.online for r in self.racks)

    def advance_heat(self):
        for z, fan in enumerate(self.fans):
            load = sum(r.online for r in self.racks[2 * z:2 * z + 2]) / 18
            self.heat[z] = 0.75 * self.heat[z] + (0 if fan else 0.4 + 1.6 * load)

    def state(self):
        return dict(
            x=self.x, y=self.y, side=self.side, target=self.target, zone=self.zone,
            destinations=[self.actions_at(i) for i in range(12)], depot_actions=self.actions_at(None),
            fault=self.fault, rev=self.rev, moves=list(self.moves()), actions=self.actions(),
            fans=self.fans, stock=self.stock, scrap=self.scrap, cargo=self.cargo,
            racks=[vars(r) for r in self.racks], message=self.message,
        )
