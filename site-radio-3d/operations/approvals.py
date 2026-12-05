"""Actions that wait for a human. The agent proposes, a phone call or the dashboard decides."""
from dataclasses import dataclass, field
import os
import secrets

# Taking capacity offline and sending the rover to pull a drive are hard to undo within a shift.
DEFAULT = "mettre_en_veille,remplacer_disque"
COOLDOWN = 12  # ticks a declined action stays off the table: one simulated hour

LABELS = {
    "maintenir": "Keep the current policy",
    "admission_normale": "Resume normal admissions",
    "limiter_50": "Limit admissions to 50 percent",
    "mettre_en_veille": "Suspend 18 idle servers",
    "reveiller_serveurs": "Wake 18 servers",
    "basculer_stockage": "Fail over storage traffic",
    "remplacer_disque": "Send the rover to replace the failed drive",
    "reconstruire_replica": "Rebuild the storage replica",
    "dismiss": "Dismiss the proposal and keep the current policy",
}
EFFECTS = {
    "maintenir": "Nothing changes.",
    "mettre_en_veille": "Eighteen servers go to sleep at the next five-minute step.",
    "remplacer_disque": "The rover is busy for 15 minutes while it swaps the drive.",
    "limiter_50": "Deferred jobs stay in the queue.",
}


def required() -> frozenset:
    names = os.getenv("SITE_RADIO_APPROVAL_TOOLS", DEFAULT)
    return frozenset(name.strip() for name in names.split(",") if name.strip())


def label(tool: str) -> str:
    if tool in LABELS:
        return LABELS[tool]
    verb, _, zone = tool.partition("_cdz")
    if zone and verb == "devier":
        return f"Route new jobs away from zone {zone}"
    if zone and verb == "inspecter":
        return f"Send the rover to inspect zone {zone}"
    return tool.replace("_", " ")


def detail(choice: dict) -> str:
    forecast = (
        f"Forecast over 15 minutes: peak temperature {choice['peak']:.1f} °C, "
        f"peak power {choice['kw']:.1f} kW, {choice['queue']} jobs queued."
    )
    return " ".join(filter(None, (EFFECTS.get(choice["tool"]), forecast)))


@dataclass
class Approval:
    tick: int
    time: str
    proposed: str
    reason: str
    events: list
    options: list
    choices: list
    token: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    call: dict = field(default_factory=lambda: dict(status="off", to=None, error=None, sid=None))
    dialogue: list = field(default_factory=list)  # what was said on the call, oldest first
    proposal: str | None = None  # id of the supervisor proposal this call is about, if any

    @property
    def permitted(self) -> set:
        return {choice["tool"] for choice in self.choices}

    def tool(self, key: str) -> str:
        for option in self.options:
            if option["key"] == key:
                return option["tool"]
        raise ValueError("Unknown option")


def build(tick, time, proposed, reason, events, choices) -> Approval:
    """Offer the proposal, the cheapest alternative that needs no approval, and the status quo."""
    by_tool = {choice["tool"]: choice for choice in choices}
    gated = required()
    outcome = lambda c: (c["score"], c["peak"], c["kw"], c["queue"])
    same = outcome(by_tool["maintenir"])  # an action that changes nothing is not an alternative
    alternative = next(
        (c["tool"] for c in choices
         if c["tool"] not in gated | {proposed, "maintenir"} and outcome(c) != same), None
    )
    tools = [proposed, alternative, "maintenir"]
    options = [
        dict(key=str(n), tool=tool, label=label(tool), detail=detail(by_tool[tool]),
             recommended=tool == proposed)
        for n, tool in enumerate((t for t in tools if t in by_tool), 1)
    ]
    return Approval(tick, time, proposed, reason, list(events), options, choices)


def from_proposal(tick, time, proposal, message, events, choices) -> Approval:
    """A supervised shift: Mistral proposed up to two actions and the operator may dismiss them."""
    by_tool = {choice["tool"]: choice for choice in choices}
    actions = [tool for tool in proposal["actions"] if tool in by_tool]
    options = [
        dict(key=str(n), tool=tool, label=label(tool), detail=detail(by_tool[tool]), recommended=n == 1)
        for n, tool in enumerate(actions, 1)
    ]
    options.append(dict(key=str(len(options) + 1), tool="dismiss", label=label("dismiss"),
                        detail="Nothing changes.", recommended=False))
    return Approval(tick, time, actions[0], message, list(events), options, choices, proposal=proposal["id"])


def refusal(a: Approval) -> str:
    """Key of the option that leaves the hall as it is: always the last one offered."""
    return a.options[-1]["key"]


def briefing(a: Approval) -> str:
    """What the agent says once the operator picks up, before it reads the options."""
    signals = ", ".join(a.events) or "none"
    reason = a.reason
    for tool in sorted(a.permitted, key=len, reverse=True):  # tool names are not speech
        reason = reason.replace(tool, label(tool).lower())
    return (
        "Hello, this is the Site Radio operations agent for the Marconi100 compute hall. "
        f"I need your approval before I act. Signals at {a.time[11:16]}: {signals}. "
        f"I recommend: {label(a.proposed)}. My reasoning: {reason} "
        "The figures are the hall model's 15-minute estimates."
    )


NO = ("no", "nope", "not", "don't", "dont", "reject", "decline", "deny", "denied", "refuse", "cancel",
      "nothing", "wait", "negative")
YES = ("yes", "yeah", "yep", "approve", "approved", "agree", "agreed", "confirm", "confirmed", "proceed",
       "okay", "ok", "sure", "affirmative", "go ahead", "do it", "go for it", "sounds good")
FILLER = {"the", "a", "to", "of", "new", "and", "percent", "current", "send", "servers", "storage", "18", "50"}


def understand(speech: str, a: Approval) -> str | None:
    """Map a spoken answer to an option key: a refusal, an agreement, or words naming one option."""
    text = " " + "".join(c if c.isalnum() or c == "'" else " " for c in speech.lower()) + " "
    text = " ".join(text.split()).join("  ")
    said = lambda phrases: any(f" {phrase} " in text for phrase in phrases)
    keys = {option["tool"]: option["key"] for option in a.options}
    words = set(text.split())
    named = [
        option["key"] for option in a.options
        if words & (set(option["label"].lower().split()) - FILLER)
    ]
    if len(named) == 1 and not (said(NO) and named[0] == keys[a.proposed]):
        return named[0]
    if said(NO):
        return refusal(a)
    if said(YES):
        return keys[a.proposed]
    return None


def confirmation(a: Approval, tool: str) -> str:
    if tool == a.proposed:
        return f"Approved. I am going ahead: {label(tool)}. Goodbye."
    return f"Understood. I will not {label(a.proposed).lower()}. Instead: {label(tool)}. Goodbye."


def view(a: Approval) -> dict:
    return dict(
        status="pending", tick=a.tick, time=a.time, proposed=a.proposed, reason=a.reason,
        events=a.events, options=a.options,
        call={k: a.call[k] for k in ("status", "to", "error")},
        dialogue=a.dialogue, blocking=a.proposal is None,
    )
