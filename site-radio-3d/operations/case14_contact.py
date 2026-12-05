"""Phone handoff for a human decision on a single simulated Case14 consultation."""
from contextlib import closing, nullcontext
import hashlib
import json
from pathlib import Path
import secrets
import sqlite3
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from uuid import UUID

import phone
from case14 import Case14Error

JOURNAL = Path(__file__).resolve().parents[2] / "runs" / "power-grid" / "phone.sqlite3"
HEALTH = {"service": "case14-phone", "instance": secrets.token_urlsafe(16)}
CLOSED = "This consultation has closed. Check the operator console. Goodbye."
UNCERTAIN = "Delivery is unconfirmed. Check your phone or continue at the desk."


def tunnel_connected(base):
    try:
        request = Request(base + "/phone/health", headers={"ngrok-skip-browser-warning": "1"})
        with urlopen(request, timeout=3) as response:
            return json.loads(response.read(1024)) == HEALTH
    except (OSError, ValueError):
        return False


def briefing(line_id):
    return (f"This is the Case 14 simulator calling about maintenance on line {line_id}. "
            "Open a consultation on the console to review the forecast and make a decision.")


class OperatorCallHandoff:
    def __init__(self, journal=JOURNAL):
        self.journal = journal

    def connect(self):
        self.journal.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.journal)
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS calls (
            request_id TEXT PRIMARY KEY, line_id INTEGER NOT NULL, run_id TEXT,
            token_hash TEXT UNIQUE NOT NULL, interactive INTEGER NOT NULL, sid TEXT)""")
        return db

    def request(self, data, *, start_call=None):
        from benchmarks.power_grid.case14_compare import LINE_COUNT

        if not isinstance(data, dict) or set(data) - {"request_id", "line_id", "run_id"}:
            return 400, {"error": "Invalid call request."}
        line_id = data.get("line_id")
        if type(line_id) is not int or not 0 <= line_id < LINE_COUNT:
            return 400, {"error": f"Select a Case 14 line from 0 to {LINE_COUNT - 1}."}
        try:
            request_id = str(UUID(str(data.get("request_id"))))
            run_id = None if data.get("run_id") is None else str(UUID(str(data["run_id"])))
        except ValueError:
            return 400, {"error": "Invalid call request or consultation ID."}
        cfg = phone.settings()
        if cfg is None:
            return 503, {"request_id": request_id, "status": "not_connected",
                         "message": "Phone service is not configured. Continue at the desk."}
        try:
            run = None
            if run_id:
                import case14_live

                run = case14_live.find_run(run_id)
                if run is None:
                    return 404, {"error": "Consultation not found. Start a new simulation."}
            # The same lock also serializes dashboard decisions and phone callbacks.
            with (run.lock if run else nullcontext()), closing(self.connect()) as db:
                previous = self.existing(db, request_id, line_id, run_id, run)
                if previous is not None:
                    return previous
                if run and (run.line_id != line_id or run.mode != "timestral" or run.choice or not run.recommendation):
                    return 409, {"error": "Select a pending Timestral consultation for this line."}
                base = cfg["public_url"]
                if run and not run.phone and (urlsplit(base).scheme != "https" or start_call is None):
                    return 503, {"request_id": request_id, "status": "tunnel_unavailable",
                                 "message": "Set the public HTTPS callback URL for this console and retry."}
                if base and not (run and run.phone) and not tunnel_connected(base):
                    return 503, {"request_id": request_id, "status": "tunnel_unavailable",
                                 "message": "The public phone URL does not reach this console. Fix the tunnel and retry."}
                token = secrets.token_urlsafe(24)
                token_hash = hashlib.sha256(token.encode()).hexdigest()
                # Commit before dialing. A timeout or process restart must never duplicate a call.
                with db:
                    inserted = db.execute("INSERT INTO calls VALUES (?, ?, ?, ?, ?, NULL) "
                                          "ON CONFLICT(request_id) DO NOTHING",
                                          (request_id, line_id, run_id, token_hash, run is not None))
                    if not inserted.rowcount:
                        return self.existing(db, request_id, line_id, run_id, run)
                if run:
                    status = "already_requested" if run.phone else "requested"
                    if run.phone is None:
                        start_call(run)
                    return 202, {"request_id": request_id, "status": status, "interactive": True, "phone": run.phone.view()}
                url = f"{base}/phone/prompt?case14={token}" if base else phone.notice_url(briefing(line_id), [])
                sid = phone.place_call(url)
                with db:
                    db.execute("UPDATE calls SET sid = ? WHERE request_id = ?", (sid, request_id))
        except Case14Error as exc:
            return exc.status, {"error": str(exc)}
        except ImportError:
            return 503, {"error": "Install the Case14 server dependencies to call about this consultation."}
        except (phone.PhoneError, sqlite3.Error, OSError):
            return 502, {"request_id": request_id, "status": "unconfirmed", "message": UNCERTAIN}
        return 202, {"request_id": request_id, "status": "requested", "interactive": False}

    @staticmethod
    def existing(db, request_id, line_id, run_id, run):
        row = db.execute("SELECT * FROM calls WHERE request_id = ?", (request_id,)).fetchone()
        if row is None:
            return None
        if (row["line_id"], row["run_id"]) != (line_id, run_id):
            return 409, {"error": "This request ID belongs to another consultation."}
        if run and run.phone:
            return 202, {"request_id": request_id, "status": "already_requested", "interactive": True,
                         "phone": run.phone.view()}
        if row["sid"] and not row["interactive"]:
            return 202, {"request_id": request_id, "status": "already_requested", "interactive": False}
        return 502, {"request_id": request_id, "status": "unconfirmed", "message": UNCERTAIN}

    def briefing_webhook(self, token, form, base, speak, signed):
        """The handler authenticates the provider before routing a call here."""
        if not token or not form.get("CallSid"):
            return phone.message_twiml(CLOSED)
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        with closing(self.connect()) as db, db:
            row = db.execute("SELECT * FROM calls WHERE token_hash = ?", (token_hash,)).fetchone()
            if row is None or row["run_id"] or (row["sid"] is not None and row["sid"] != form["CallSid"]):
                return phone.message_twiml(CLOSED)
            if row["sid"] is None:
                if not signed:
                    return phone.message_twiml(CLOSED)
                # A signed callback confirms delivery if the Calls API response was lost.
                changed = db.execute("UPDATE calls SET sid = ? WHERE token_hash = ? AND (sid IS NULL OR sid = ?)",
                                     (form["CallSid"], token_hash, form["CallSid"]))
                if not changed.rowcount:
                    return phone.message_twiml(CLOSED)
        text = briefing(row["line_id"])
        return phone.message_twiml(text, play=speak(base, text, 3))
