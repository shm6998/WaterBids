"""Accounts, per-user data, Stripe billing, alert routing, and saved-search digests."""

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from tests.conftest import nyc_raw
from waterbid import accounts, billing, config, db, digest, monitor
from waterbid.search import SearchCriteria, prepare
from waterbid.sources import NYC

ALICE = {"sub": "auth0|alice", "email": "alice@example.com", "email_verified": True, "name": "Alice"}
BOB = {"sub": "google-oauth2|bob", "email": "bob@example.com", "email_verified": True, "name": "Bob"}


def item(notice_id="P1", **extra):
    return {"Source": "NYC City Record", "Notice ID": notice_id, "Title": f"Contract {notice_id}", **extra}


# ------------------------------------------------------------- accounts

def test_sign_in_creates_and_updates_users(temp_db):
    user = accounts.from_claims(ALICE)
    assert (user.user_id, user.email, user.plan, user.is_pro) == ("auth0|alice", "alice@example.com", "free", False)
    accounts.from_claims({**ALICE, "name": "Alice Smith"})
    assert db.get_user("auth0|alice")["name"] == "Alice Smith"
    with pytest.raises(ValueError):
        accounts.from_claims({"email": "nobody@example.com"})


def test_admin_requires_verified_email(temp_db, monkeypatch):
    monkeypatch.setattr(config, "get_secret", lambda name: "alice@example.com" if name == "ADMIN_EMAILS" else None)
    assert accounts.from_claims(ALICE).is_admin
    impostor = accounts.from_claims({**ALICE, "sub": "auth0|impostor", "email_verified": False})
    assert not impostor.is_admin and not impostor.is_pro


def test_watchlists_are_private_per_user(temp_db):
    alice, bob = accounts.from_claims(ALICE), accounts.from_claims(BOB)
    db.save_to_watchlist(alice.user_id, item("A1"))
    db.save_to_watchlist(bob.user_id, item("B1"))
    db.save_to_watchlist(bob.user_id, item("A1"))  # both may track the same notice
    assert [i["Notice ID"] for i in db.load_watchlist(alice.user_id)] == ["A1"]
    assert sorted(i["Notice ID"] for i in db.load_watchlist(bob.user_id)) == ["A1", "B1"]
    assert not db.remove_from_watchlist(alice.user_id, "NYC City Record", "B1")
    assert db.remove_from_watchlist(bob.user_id, "NYC City Record", "B1")
    assert not db.update_watchlist_tracking(alice.user_id, "NYC City Record", "B1", "Won", "")


def test_saved_searches_are_private_and_limited(temp_db):
    alice, bob = accounts.from_claims(ALICE), accounts.from_claims(BOB)
    search_id = db.create_saved_search(alice.user_id, "  NY   wastewater ", SearchCriteria().to_dict())
    assert db.list_saved_searches(alice.user_id)[0]["name"] == "NY wastewater"
    assert db.list_saved_searches(bob.user_id) == []
    assert not db.delete_saved_search(bob.user_id, search_id)
    for n in range(db.MAX_SAVED_SEARCHES - 1):
        db.create_saved_search(alice.user_id, f"s{n}", {})
    with pytest.raises(ValueError, match="up to"):
        db.create_saved_search(alice.user_id, "one too many", {})
    with pytest.raises(ValueError):
        db.create_saved_search(bob.user_id, "   ", {})


def test_saved_criteria_round_trip_and_reject_tampering():
    criteria = SearchCriteria(topic="Wastewater", keyword="pfas")
    assert SearchCriteria.from_dict(criteria.to_dict()) == criteria
    for bad in ({"topic": "Nope"}, {"sources": ["evil"]}, {"minimum_relevance": "x"}, "not a dict"):
        with pytest.raises(ValueError):
            SearchCriteria.from_dict(bad)


# ------------------------------------------------------------ migration

def test_existing_single_user_database_migrates_to_local_user(tmp_path, monkeypatch):
    path = tmp_path / "old.sqlite3"
    with sqlite3.connect(path) as con:
        con.executescript("""
            CREATE TABLE watchlist (source TEXT NOT NULL, notice_id TEXT NOT NULL, payload TEXT NOT NULL,
                                    saved_at TEXT NOT NULL, PRIMARY KEY (source, notice_id));
            CREATE TABLE deadline_events (id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL,
                notice_id TEXT NOT NULL, title TEXT, previous_deadline TEXT NOT NULL, current_deadline TEXT NOT NULL,
                detected_at TEXT NOT NULL, notified INTEGER NOT NULL DEFAULT 0,
                UNIQUE (source, notice_id, previous_deadline, current_deadline));
            CREATE INDEX idx_events_pending ON deadline_events (notified);""")
        con.execute("INSERT INTO watchlist VALUES (?, ?, ?, ?)",
                    ("NYC City Record", "P1", json.dumps(item()), "2026-11-11T00:00:00+00:00"))
        con.execute("INSERT INTO deadline_events (source, notice_id, title, previous_deadline, current_deadline, "
                    "detected_at, notified) VALUES ('NYC City Record', 'P1', 'x', 'a', 'b', 'now', 1)")
    monkeypatch.setattr(config, "database_url", lambda: None)
    monkeypatch.setattr(config, "DB_PATH", path)
    assert db.load_watchlist(db.LOCAL_USER)[0]["Notice ID"] == "P1"
    assert db.event_counts(db.LOCAL_USER) == {"total": 1, "pending": 0}
    db.save_to_watchlist("someone-else", item("P2"))  # new schema accepts other users


# -------------------------------------------------------------- billing

class FakeStripe:
    def __init__(self, session=None, subscriptions=()):
        self.created = []
        self.session = session
        self.subs = [SimpleNamespace(status=s) for s in subscriptions]
        sessions = SimpleNamespace(create=self._create, retrieve=lambda sid: self.session)
        self.v1 = SimpleNamespace(
            checkout=SimpleNamespace(sessions=sessions),
            subscriptions=SimpleNamespace(list=lambda params: SimpleNamespace(data=self.subs)),
            billing_portal=SimpleNamespace(sessions=SimpleNamespace(
                create=lambda params: SimpleNamespace(url="https://billing.stripe.test/portal"))),
        )

    def _create(self, params):
        self.created.append(params)
        return SimpleNamespace(url="https://checkout.stripe.test/c")


@pytest.fixture
def stripe_env(monkeypatch):
    secrets = {"STRIPE_SECRET_KEY": "sk_test_x", "STRIPE_PRICE_ID": "price_123"}
    monkeypatch.setattr(config, "get_secret", lambda name: secrets.get(name))
    fake = FakeStripe()
    monkeypatch.setattr(billing, "_client", lambda: fake)
    return fake


def test_checkout_is_tied_to_the_account(temp_db, stripe_env):
    user = accounts.from_claims(ALICE)
    assert billing.checkout_url(user, "https://waterbid.app/account?embed=true") == "https://checkout.stripe.test/c"
    params = stripe_env.created[0]
    assert params["client_reference_id"] == "auth0|alice"
    assert params["customer_email"] == "alice@example.com"
    assert params["line_items"] == [{"price": "price_123", "quantity": 1}]
    assert params["success_url"] == "https://waterbid.app/account?embed=true&checkout={CHECKOUT_SESSION_ID}"


def test_completed_checkout_grants_pro_only_to_its_owner(temp_db, stripe_env):
    alice, bob = accounts.from_claims(ALICE), accounts.from_claims(BOB)
    stripe_env.session = SimpleNamespace(client_reference_id=alice.user_id, status="complete", customer="cus_1")
    stripe_env.subs = [SimpleNamespace(status="active")]
    assert not billing.complete_checkout(bob, "cs_test_1")  # someone else's session
    assert db.get_user(bob.user_id)["plan"] == "free"
    assert billing.complete_checkout(alice, "cs_test_1")
    assert db.get_user(alice.user_id)["plan"] == "pro"
    assert not billing.complete_checkout(alice, "not-a-session")


def test_plan_follows_subscription_status(temp_db, stripe_env):
    user = accounts.from_claims(ALICE)
    db.set_stripe_customer(user.user_id, "cus_1")
    stripe_env.subs = [SimpleNamespace(status="canceled"), SimpleNamespace(status="past_due")]
    assert billing.refresh_plan(user.user_id, "cus_1") == "pro"
    stripe_env.subs = [SimpleNamespace(status="canceled")]
    assert billing.refresh_plan(user.user_id, "cus_1") == "free"


def test_current_plan_uses_cache_then_rechecks(temp_db, stripe_env):
    user = accounts.from_claims(ALICE)
    db.set_stripe_customer(user.user_id, "cus_1")
    db.set_plan(user.user_id, "pro")
    stripe_env.subs = []
    row = db.get_user(user.user_id)
    assert billing.current_plan(row) == "pro"  # checked moments ago
    later = datetime.now(timezone.utc) + billing.PLAN_RECHECK + timedelta(minutes=1)
    assert billing.current_plan(row, now=later) == "free"


# -------------------------------------------------------- alert routing

class Recorder:
    name = "recorder"

    def __init__(self):
        self.sent = []

    def send(self, event):
        self.sent.append((event["user_id"], event.get("email")))


def test_alerts_route_by_user_and_plan(temp_db, monkeypatch):
    monkeypatch.setattr(monitor, "email_configured", lambda: True)
    pro, free = accounts.from_claims(ALICE), accounts.from_claims(BOB)
    db.set_plan(pro.user_id, "pro")
    for owner in (db.LOCAL_USER, pro.user_id, free.user_id):
        db.record_deadline_change(owner, "NYC City Record", "X", "Contract", "2026-11-18", "2026-11-25")
    local, email = Recorder(), Recorder()
    stage = monitor.deliver_notifications(local, email)
    assert local.sent == [(db.LOCAL_USER, None)]
    assert email.sent == [(pro.user_id, "alice@example.com")]
    assert "1 shown on the website only" in stage.summary
    assert db.pending_events() == []


def test_monitor_checks_each_users_baseline_independently(temp_db):
    now = datetime.now(timezone.utc)
    db.store_notices(NYC, [nyc_raw(due_date="2026-11-25T16:00:00.000")], monitor.nyc.notice_key)
    for owner in ("u1", "u2"):
        db.save_to_watchlist(owner, item("82627P0002", **{"Source deadline": "2026-11-18T16:00:00.000"}))
    monitor.check_deadlines(now)
    assert db.event_counts("u1")["total"] == 1 and db.event_counts("u2")["total"] == 1
    assert monitor.check_deadlines(now, user_id="u1").summary.startswith("1 tracked")


# --------------------------------------------------------------- digest

def test_digest_seeds_then_emails_only_new_matches(temp_db):
    pro = accounts.from_claims(ALICE)
    db.set_plan(pro.user_id, "pro")
    db.create_saved_search(pro.user_id, "Stormwater", SearchCriteria(sources=(NYC,), deadline_filter="Include closed").to_dict())
    sent = []
    sender = lambda to, subject, body: sent.append((to, subject, body))  # noqa: E731

    first = [prepare(NYC, [nyc_raw()])]
    assert digest.run(first, sender).searches_seeded == 1 and sent == []

    second = [prepare(NYC, [nyc_raw(), nyc_raw(request_id="2", pin="NEW1", short_title="Stormwater culvert repair")])]
    result = digest.run(second, sender)
    assert result.emails_sent == 1
    to, subject, body = sent[0]
    assert to == "alice@example.com" and "1 new opportunity" in subject
    assert "Stormwater culvert repair" in body and "Green infrastructure design" not in body

    assert digest.run(second, sender).emails_sent == 1 - 1  # nothing new the next day


def test_digest_failure_is_retried_next_run(temp_db):
    pro = accounts.from_claims(ALICE)
    db.set_plan(pro.user_id, "pro")
    db.create_saved_search(pro.user_id, "All", SearchCriteria(sources=(NYC,), deadline_filter="Include closed").to_dict())
    digest.run([prepare(NYC, [])], lambda *a: None)
    batch = [prepare(NYC, [nyc_raw()])]

    def broken(*args):
        raise OSError("smtp down")

    assert digest.run(batch, broken).failures
    delivered = []
    assert digest.run(batch, lambda *a: delivered.append(a)).emails_sent == 1 and delivered


def test_free_users_get_no_digest(temp_db):
    free = accounts.from_claims(BOB)
    db.create_saved_search(free.user_id, "All", SearchCriteria(sources=(NYC,)).to_dict())
    assert digest.run([prepare(NYC, [nyc_raw()])], lambda *a: pytest.fail("free users are not emailed")).summary
