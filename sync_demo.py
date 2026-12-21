"""Offline sync, shown with a pretend phone. Double-click sync_demo.bat, or run:  .venv\\Scripts\\python sync_demo.py

It uses the real API code and the real database, but everything is undone at the end and no SMS is sent.
The Phone class also shows the Flutter app what it has to do.
"""
import base64
import gzip
import json
import os
import random
import re
import secrets
import sqlite3
import sys
import tempfile
import time
import uuid
from datetime import date
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.devices import signed_text


class Offline(Exception):
    """No internet, or the answer got lost on the way."""


class Phone:
    """Works without internet: saves into an encrypted file first, and syncs later."""

    def __init__(self, http, file):
        self.http = http
        self.online = True
        self.lose_next_answer = False
        self.clock_error = 0            # seconds this phone's clock is wrong by
        self.clock_fix = 0              # learned from the server
        # On a real phone both keys are kept in Android Keystore / Apple Keychain, never in a file.
        self.vault = AESGCM(AESGCM.generate_key(bit_length=256))
        self.private_key = Ed25519PrivateKey.generate()
        self.device_id = None
        self.db = sqlite3.connect(file)
        self.db.execute("CREATE TABLE box (kind TEXT, id TEXT, data BLOB, PRIMARY KEY (kind, id))")

    # ----- the encrypted box (AES-256-GCM) -----
    def put(self, kind, id, value):
        nonce = secrets.token_bytes(12)
        data = nonce + self.vault.encrypt(nonce, json.dumps(value).encode(), f"{kind}|{id}".encode())
        self.db.execute("INSERT OR REPLACE INTO box VALUES (?, ?, ?)", (kind, id, data))

    def open(self, kind, id, data):
        return json.loads(self.vault.decrypt(data[:12], data[12:], f"{kind}|{id}".encode()))

    def get(self, kind, id, default=None):
        row = self.db.execute("SELECT data FROM box WHERE kind = ? AND id = ?", (kind, id)).fetchone()
        return self.open(kind, id, row[0]) if row else default

    def all(self, kind):
        return {i: self.open(kind, i, d) for i, d in
                self.db.execute("SELECT id, data FROM box WHERE kind = ? ORDER BY rowid", (kind,)).fetchall()}

    def forget(self, kind, id):
        self.db.execute("DELETE FROM box WHERE kind = ? AND id = ?", (kind, id))

    # ----- signed requests -----
    def register(self, name):
        key = base64.b64encode(self.private_key.public_key().public_bytes_raw()).decode()
        answer = self.http.post("/v1/sync/devices", json={"name": name, "public_key": key})
        if answer.status_code == 201:
            self.device_id = answer.json()["device_id"]
        return answer

    def sign(self, method, target, body=b""):
        """Returns everything needed to send one request."""
        stamp, nonce = str(int(time.time()) + self.clock_error + self.clock_fix), secrets.token_urlsafe(16)
        signature = self.private_key.sign(signed_text(self.device_id, method, target, stamp, nonce, body))
        return {"method": method, "url": target, "content": body, "headers": {
            "X-Device-Id": self.device_id, "X-Timestamp": stamp, "X-Nonce": nonce,
            "X-Signature": base64.b64encode(signature).decode()}}

    def send(self, method, target, value=None):
        if not self.online:
            raise Offline
        body = b"" if value is None else gzip.compress(json.dumps(value).encode())
        for _ in range(2):
            asked = self.sign(method, target, body)
            if body:
                asked["headers"]["Content-Encoding"] = "gzip"
            answer = self.http.request(**asked)
            if answer.status_code != 401 or "x-server-time" not in answer.headers:
                break
            self.clock_fix = int(answer.headers["x-server-time"]) - int(time.time()) - self.clock_error
        if self.lose_next_answer:
            self.lose_next_answer = False
            raise Offline
        answer.raise_for_status()
        return answer.json()

    @staticmethod
    def wait_before(attempt, server_says=0):
        """Exponential backoff with jitter: 1000 phones that come back together don't all call at the same second."""
        return max(server_says, random.uniform(0, min(300, 2 ** attempt)))

    # ----- what the app does -----
    def write(self, type, **fields):
        """Saved on the phone at once, with or without internet. The op_id never changes, however often it is sent."""
        op_id = str(uuid.uuid4())
        with self.db:
            self.put("outbox", op_id, {"op_id": op_id, "type": type, **fields})
        return op_id

    def version(self, table, record_id):
        return self.get("record", f"{table}:{record_id}")["version"]

    def push(self):
        """Sends the outbox. A record leaves the outbox only after the server has answered for it."""
        results = []
        while waiting := list(self.all("outbox").values())[:100]:
            answers = self.send("POST", "/v1/sync/push", {"operations": waiting})["results"]
            with self.db:
                for a in answers:
                    op = self.get("outbox", a["op_id"])
                    self.forget("outbox", a["op_id"])
                    if a["status"] != "applied":
                        self.put("problem", a["op_id"], {"mine": op, "answer": a})  # shown to the user
            results += answers
        return results

    def pull(self):
        """Gets only what changed. The rows and the new cursor are saved together."""
        changes, more = [], True
        while more:
            page = self.send("GET", f"/v1/sync/pull?cursor={self.get('meta', 'cursor', 0)}&limit=200")
            with self.db:
                for c in page["changes"]:
                    id = f"{c['table']}:{c['record_id']}"
                    self.forget("record", id) if c["deleted"] else self.put("record", id, c)
                if "animal_ids" in page:
                    for id, r in self.all("record").items():
                        if r["data"]["animal_id"] not in page["animal_ids"]:
                            self.forget("record", id)
                self.put("meta", "cursor", page["cursor"])
            changes += page["changes"]
            more = page["has_more"]
        return changes


# ---------- The story for the jury ----------
def title(n, words):
    print(f"\n{n}. {words}\n" + "-" * 70)
    time.sleep(0.4)


def verdict(answer):
    return f"{answer.status_code} {'refused' if answer.status_code >= 400 else 'ACCEPTED'}"


def story(http, db, sent, folder):
    from sqlalchemy import text
    count = lambda: db.execute(text("SELECT count(*) FROM vaccinations")).scalar()
    care = db.execute(text("SELECT c.animal_id, p.phone, p.name, f.phone AS farmer_phone, f.name AS farmer "
                           "FROM paravet_care c JOIN paravets p USING (paravet_id) JOIN farmers f USING (farmer_id) "
                           "JOIN animals a USING (animal_id) WHERE p.status = 'active' AND a.status = 'active' "
                           "ORDER BY 1 LIMIT 1")).one()
    cow, today = care.animal_id, date.today().isoformat()
    db.execute(text("DELETE FROM vaccinations WHERE animal_id = :a AND given_on = :d"), {"a": cow, "d": today})

    def login(phone, role):
        http.cookies.clear()
        http.post("/auth/otp/request", json={"phone": phone, "role": role})
        code = re.search(r"[0-9]{6}", sent[-1]).group()
        assert http.post("/auth/otp/verify", json={"phone": phone, "role": role, "otp": code}).status_code == 200
        return dict(http.cookies)

    title(1, f"{care.name} logs in and the phone is registered")
    paravet = login(care.phone, "paravet")
    file = Path(folder) / "phone.db"
    phone = Phone(http, file)
    print("   Registered:", phone.register("Demo phone").status_code == 201, "(the server got only the PUBLIC key)")
    print("   First sync brought", len(phone.pull()), "records. Only animals in this paravet's care.")

    title(2, "No internet in the village. Work goes on")
    phone.online = False
    dose = phone.write("vaccination.add", animal_id=cow, vaccine_id=2, given_on=today)
    phone.write("treatment.add", animal_id=cow, medicine="Meloxicam", treated_on=today)
    try:
        phone.push()
    except Offline:
        print("   Sync failed: no internet.", len(phone.all("outbox")), "records are waiting safely on the phone.")
    raw = file.read_bytes()
    print("   Is the word 'Meloxicam' readable in the phone's file?", b"Meloxicam" in raw, "(AES-256)")
    print("   What a thief sees:", phone.db.execute("SELECT data FROM box WHERE kind = 'outbox'").fetchone()[0][:24].hex(), "...")

    title(3, "Internet is back, but the answer gets lost on the way")
    before = count()
    phone.online = phone.lose_next_answer = True
    try:
        phone.push()
    except Offline:
        print("   The server saved it, but the phone doesn't know. It will try again.")
    print("   Waiting times it would use:", ", ".join(f"{phone.wait_before(n):.1f}s" for n in range(1, 6)), "(longer, and random)")
    for r in phone.push():
        print(f"   Sent again -> {r['status']}, already saved before: {r['duplicate']}")
    print("   New vaccinations in PostgreSQL:", count() - before, "(not 2)")

    title(4, "An attacker tries")
    good = phone.sign("GET", "/v1/sync/pull?cursor=0&limit=200")
    http.request(**good)
    print("   Copies a request and sends it again ->", verdict(http.request(**good)))
    bad = phone.sign("POST", "/v1/sync/push", b'{"operations": []}')
    print("   Changes the data on the way         ->", verdict(http.request(**{**bad, "content": b'{"operations": [1]}'})))
    thief = Phone(http, Path(folder) / "thief.db")
    thief.device_id = phone.device_id
    print("   Uses the login on another phone     ->", verdict(http.request(**thief.sign("GET", "/v1/sync/pull"))))

    title(5, "Two people change the same cow")
    phone.pull()
    seen = phone.version("animals", cow)
    login(care.farmer_phone, "farmer")
    other = Phone(http, Path(folder) / "farmer.db")
    other.register("Farmer phone")
    other.pull()
    other.write("animal.edit", animal_id=cow, base_version=other.version("animals", cow), status="sold")
    print(f"   {care.farmer} marks the cow as sold    ->", other.push()[0]["status"])
    http.cookies.clear()
    http.cookies.update(paravet)
    phone.write("animal.edit", animal_id=cow, base_version=seen, status="dead")
    answer = phone.push()[0]
    print(f"   {care.name} (old copy) marks it as dead ->", answer["status"], f"(server has: {answer['server_copy']['status']})")
    print("   Nothing is overwritten silently. The phone shows both copies.")

    title(6, "Only the changes are downloaded, and deleted records stay deleted")
    changes = phone.pull()
    print("   Records downloaded this time:", len(changes), "of", len(phone.all("record")))
    record = next(r["record_id"] for r in phone.all("record").values()
                  if r["table"] == "vaccinations" and r["data"]["given_on"] == today)
    phone.write("record.delete", table="vaccinations", record_id=record, base_version=phone.version("vaccinations", record))
    print("   Delete the wrong dose              ->", phone.push()[0]["status"])
    phone.put("outbox", dose, {"op_id": dose, "type": "vaccination.add", "animal_id": cow, "vaccine_id": 2, "given_on": today})
    phone.push()
    phone.pull()
    print("   An old retry arrives late. Is the dose back?", f"vaccinations:{record}" in phone.all("record"))

    title(7, "The phone is lost")
    print("   Removed from the account           ->", verdict(http.delete(f"/v1/sync/devices/{phone.device_id}")).replace("ACCEPTED", "done"))
    print("   The lost phone tries to sync       ->", verdict(http.request(**phone.sign("GET", "/v1/sync/pull"))))
    phone.db.close(), other.db.close(), thief.db.close()


def main():
    os.environ.setdefault("APP_ENV", "development")
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session
    from app import sms
    from app.database import DEMO, OWNER_URL, get_db
    from app.main import app
    if DEMO or os.environ["APP_ENV"] != "development":
        sys.exit("This demo needs the database on your own laptop.")
    sent = []
    sms.send_sms = lambda phone, message: sent.append(message)  # no real SMS from this demo
    print("PashuSetu offline sync demo. Everything is undone at the end.")
    with create_engine(OWNER_URL).connect() as conn, tempfile.TemporaryDirectory() as folder:
        everything = conn.begin()
        db = Session(bind=conn, join_transaction_mode="create_savepoint")
        app.dependency_overrides[get_db] = lambda: db
        try:
            db.execute(text("DELETE FROM auth.rate_limits"))
            with TestClient(app) as http:
                story(http, db, sent, folder)
        finally:
            db.close()
            everything.rollback()
    print("\nDone. The database is exactly as it was before.")


if __name__ == "__main__":
    import warnings
    warnings.filterwarnings("ignore")
    main()
