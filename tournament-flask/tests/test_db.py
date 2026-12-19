from datetime import timedelta
from sqlalchemy import update


def _reg(db, ev, dv, n="A"):
    return db.register(ev["id"], dv["id"], n, f"{n.lower()}@example.com", "0917 000 1111", "Partner " + n)


def _force_expire(db, ref):
    with db.engine().begin() as c:
        c.execute(update(db.registrations)
                  .where(db.registrations.c.ref == ref)
                  .values(hold_until=db.now() - timedelta(hours=1)))


def test_cap_is_enforced_by_pending_and_confirmed(db, division):
    ev, dv = division
    assert _reg(db, ev, dv, "A")[1] is None
    assert _reg(db, ev, dv, "B")[1] is None
    ref, err = _reg(db, ev, dv, "C")
    assert ref is None and "filled" in err
    assert db.list_divisions(ev["id"])[0]["left"] == 0


def test_reject_frees_a_slot(db, division):
    ev, dv = division
    ref, _ = _reg(db, ev, dv, "A")
    _reg(db, ev, dv, "B")
    reg = db.get_by_ref(ref)
    assert db.set_status(reg["id"], "rejected", "no") is None
    assert _reg(db, ev, dv, "C")[1] is None


def test_expired_hold_frees_a_slot(db, division):
    ev, dv = division
    ref, _ = _reg(db, ev, dv, "A")
    _reg(db, ev, dv, "B")
    _force_expire(db, ref)
    assert db.get_by_ref(ref)["status"] == "expired"
    assert db.list_divisions(ev["id"])[0]["left"] == 1


def test_confirming_expired_entry_rechecks_cap(db, division):
    ev, dv = division
    ref, _ = _reg(db, ev, dv, "A")
    _reg(db, ev, dv, "B")
    _force_expire(db, ref)
    _reg(db, ev, dv, "C")  # takes the freed slot
    reg = db.get_by_ref(ref)
    assert "full" in db.set_status(reg["id"], "confirmed").lower()


def test_extend_hold_revives_pending(db, division):
    ev, dv = division
    ref, _ = _reg(db, ev, dv, "A")
    _force_expire(db, ref)
    reg = db.get_by_ref(ref)
    assert db.extend_hold(reg["id"], 48) is None
    assert db.get_by_ref(ref)["status"] == "pending"


def test_reference_lookup_is_case_insensitive(db, division):
    ev, dv = division
    ref, _ = _reg(db, ev, dv, "A")
    assert db.get_by_ref(ref.lower())["ref"] == ref


def test_singles_registration_needs_no_partner(db):
    db.add_event("Solo Cup", "Feb 1", "Court B", 24)
    ev = db.list_events()[0]
    db.add_division(ev["id"], "Open Singles", "singles", 8, 300)
    dv = db.list_divisions(ev["id"])[0]
    ref, err = db.register(ev["id"], dv["id"], "Solo Player", "solo@example.com", "0917 000 1111")
    assert err is None and db.get_by_ref(ref)["p2_name"] is None


def test_closed_event_rejects_registration(db, division):
    ev, dv = division
    db.set_event(ev["id"], is_open=0)
    ref, err = _reg(db, ev, dv, "A")
    assert ref is None and "closed" in err


# ---- hold length (24h default) ----

def _hold_hours(db, ref):
    r = db.get_by_ref(ref)
    return (r["hold_until"] - r["created_at"]).total_seconds() / 3600


def test_new_events_hold_24_hours_by_default(db):
    db.add_event("Default Hold", "Mar 1", "Court C")
    ev = db.list_events()[0]
    assert ev["hold_hours"] == 24
    db.add_division(ev["id"], "Open", "singles", 4, 0)
    dv = db.list_divisions(ev["id"])[0]
    ref, _ = db.register(ev["id"], dv["id"], "P", "p@example.com", "0917 000 1111")
    assert abs(_hold_hours(db, ref) - 24) < 0.01


def test_missing_hold_hours_falls_back_to_24(db, division):
    ev, dv = division
    db.set_event(ev["id"], hold_hours=None)
    ref, _ = _reg(db, ev, dv, "A")
    assert abs(_hold_hours(db, ref) - 24) < 0.01


def test_event_hold_hours_is_respected(db, division):
    ev, dv = division
    db.set_event(ev["id"], hold_hours=48)
    ref, _ = _reg(db, ev, dv, "A")
    assert abs(_hold_hours(db, ref) - 48) < 0.01


# ---- one team contact ----

def test_team_contact_is_stored_once(db, division):
    ev, dv = division
    ref, err = db.register(ev["id"], dv["id"], " Ana ", " ana@example.com ", " 0917 123 4567 ", " Ben ")
    assert err is None
    r = db.get_by_ref(ref)
    assert (r["p1_name"], r["p2_name"]) == ("Ana", "Ben")
    assert (r["contact_email"], r["contact_phone"]) == ("ana@example.com", "09171234567")  # stored without spaces
    assert "p1_contact" not in r and "p2_contact" not in r


def test_contact_email_and_phone_are_required(db, division):
    ev, dv = division
    assert "email" in db.register(ev["id"], dv["id"], "A", "", "0917", "B")[1]
    assert "email" in db.register(ev["id"], dv["id"], "A", "not-an-email", "0917", "B")[1]
    assert "phone" in db.register(ev["id"], dv["id"], "A", "a@example.com", "  ", "B")[1]
    assert "name" in db.register(ev["id"], dv["id"], " ", "a@example.com", "0917", "B")[1]
    assert db.list_divisions(ev["id"])[0]["taken"] == 0


def test_doubles_needs_partner_name(db, division):
    ev, dv = division
    ref, err = db.register(ev["id"], dv["id"], "A", "a@example.com", "0917 000 1111")
    assert ref is None and "partner" in err


def test_division_must_belong_to_event(db, division):
    ev, dv = division
    db.add_event("Other", "Apr 1", "Court D")
    other = db.list_events()[0]
    ref, err = db.register(other["id"], dv["id"], "A", "a@example.com", "0917", "B")
    assert ref is None and err


# ---- extend_hold / revive re-checks the cap ----

def _fill_after(db, ev, dv, ref, status):
    """Put `ref` in `status`, then let two other teams fill the division (cap 2)."""
    reg = db.get_by_ref(ref)
    if status == "expired":
        _force_expire(db, ref)
    else:
        assert db.set_status(reg["id"], status) is None
    assert _reg(db, ev, dv, "C")[1] is None
    return reg["id"]


def test_extend_hold_rechecks_cap_for_rejected(db, division):
    ev, dv = division
    ref, _ = _reg(db, ev, dv, "A")
    _reg(db, ev, dv, "B")
    reg_id = _fill_after(db, ev, dv, ref, "rejected")
    assert "full" in db.extend_hold(reg_id, 24).lower()
    assert db.get_by_ref(ref)["status"] == "rejected"
    assert db.list_divisions(ev["id"])[0]["taken"] == 2


def test_extend_hold_rechecks_cap_for_cancelled(db, division):
    ev, dv = division
    ref, _ = _reg(db, ev, dv, "A")
    _reg(db, ev, dv, "B")
    reg_id = _fill_after(db, ev, dv, ref, "cancelled")
    assert "full" in db.extend_hold(reg_id, 24).lower()
    assert db.get_by_ref(ref)["status"] == "cancelled"


def test_extend_hold_rechecks_cap_for_expired(db, division):
    ev, dv = division
    ref, _ = _reg(db, ev, dv, "A")
    _reg(db, ev, dv, "B")
    reg_id = _fill_after(db, ev, dv, ref, "expired")
    assert "full" in db.extend_hold(reg_id, 24).lower()
    assert db.get_by_ref(ref)["status"] == "expired"


def test_extend_hold_revives_rejected_when_there_is_room(db, division):
    ev, dv = division
    ref, _ = _reg(db, ev, dv, "A")
    reg = db.get_by_ref(ref)
    db.set_status(reg["id"], "rejected")
    assert db.extend_hold(reg["id"], 24) is None
    assert db.get_by_ref(ref)["status"] == "pending"


def test_extend_hold_on_pending_extends_even_when_full(db, division):
    ev, dv = division
    ref, _ = _reg(db, ev, dv, "A")
    _reg(db, ev, dv, "B")
    reg = db.get_by_ref(ref)
    assert db.extend_hold(reg["id"], 48) is None
    r = db.get_by_ref(ref)
    assert r["status"] == "pending" and r["hold_until"] > reg["hold_until"]


def test_extend_hold_leaves_confirmed_alone(db, division):
    ev, dv = division
    ref, _ = _reg(db, ev, dv, "A")
    reg = db.get_by_ref(ref)
    db.set_status(reg["id"], "confirmed")
    assert db.extend_hold(reg["id"], 24) is not None
    assert db.get_by_ref(ref)["status"] == "confirmed"


def test_set_status_back_to_pending_rechecks_cap(db, division):
    ev, dv = division
    ref, _ = _reg(db, ev, dv, "A")
    _reg(db, ev, dv, "B")
    reg_id = _fill_after(db, ev, dv, ref, "rejected")
    assert "full" in db.set_status(reg_id, "pending").lower()
    assert db.get_by_ref(ref)["status"] == "rejected"


# ---- payment QR per event ----

def test_event_qr_has_no_site_wide_fallback(db, division):
    ev, _ = division
    db.save_asset("qr", b"site")  # an old site-wide QR must not be shown
    assert db.get_event_qr(ev["id"]) is None
    db.save_event_qr(ev["id"], b"event")
    assert db.get_event_qr(ev["id"]) == b"event"
    db.delete_event_qr(ev["id"])
    assert db.get_event_qr(ev["id"]) is None


def test_switching_to_in_person_deletes_qr(db, division):
    ev, _ = division
    db.save_event_qr(ev["id"], b"event")
    db.set_event(ev["id"], payment_mode="in_person")
    assert db.get_event_qr(ev["id"]) is None
    assert db.get_event(ev["id"])["payment_mode"] == "in_person"


def test_event_stores_organizer_and_rejects_bad_payment_mode(db):
    import pytest
    ev_id = db.add_event("Club Night", "Mar 1", "Gym", 24, "Pay at the desk",
                         "Pikol Club", "0917 000 0000", "in_person")
    ev = db.get_event(ev_id)
    assert (ev["organizer"], ev["organizer_contact"], ev["payment_mode"]) == ("Pikol Club", "0917 000 0000", "in_person")
    with pytest.raises(ValueError):
        db.add_event("X", "", "", payment_mode="crypto")
    with pytest.raises(ValueError):
        db.set_event(ev_id, payment_mode="crypto")


def test_event_qrs_are_separate(db, division):
    ev, _ = division
    db.add_event("Other", "Apr 1", "Court D")
    other = db.list_events()[0]
    db.save_event_qr(ev["id"], b"one")
    db.save_event_qr(other["id"], b"two")
    assert db.get_event_qr(ev["id"]) == b"one"
    assert db.get_event_qr(other["id"]) == b"two"


# ---- config ----

def test_secret_reads_env_only(db, monkeypatch):
    monkeypatch.setenv("PIKOL_TEST_SECRET", "abc")
    assert db.secret("PIKOL_TEST_SECRET") == "abc"
    assert db.secret("PIKOL_MISSING", "dflt") == "dflt"
    import inspect
    assert "streamlit" not in inspect.getsource(db)
