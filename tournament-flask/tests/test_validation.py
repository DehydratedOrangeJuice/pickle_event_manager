"""Bad input on every form: the app must refuse it with a clear message (or clean it),
never store it, and never crash with a server error."""
import pytest

import validate as v
from test_app import PNG, event_form, login, post, team

HUGE = "9" * 30


# ---- validate.py ----

def test_text_drops_control_and_invisible_characters():
    assert v.text("  An\x00a\u200b  \t Cruz\x07 ") == "Ana Cruz"
    assert v.text("line one\r\n\n\n\nline\x00 two", 100, multiline=True) == "line one\n\nline two"
    assert v.text("Ana\nCruz") == "Ana Cruz"
    assert v.text("\u202eevil") == "evil"  # right-to-left override
    assert v.text("x" * 500, 10) == "x" * 10
    assert v.text(None) == ""


@pytest.mark.parametrize("good", ["Ana", "José Rizal", "María-Clara D. Santos", "O'Neil", "Team 2 Ana"])
def test_person_name_accepts(good):
    assert v.person_name(good) == (good, None)


@pytest.mark.parametrize("bad", ["!!!", "123", "\u200b\u200b", "<script>alert(1)</script>",
                                 "=HYPERLINK(1)", "ana@example.com", "A" * 101, "{{ 7*7 }}"])
def test_person_name_refuses(bad):
    name, err = v.person_name(bad)
    assert name is None  # err is None only for a blank name; the caller asks for one


@pytest.mark.parametrize("good,stored", [
    ("ana@example.com", "ana@example.com"),
    ("Ana.Cruz+pikol@Mail.Example.PH", "Ana.Cruz+pikol@mail.example.ph"),
    (" ana@example.com ", "ana@example.com"),
])
def test_email_accepts(good, stored):
    assert v.email(good) == (stored, None)


@pytest.mark.parametrize("bad", ["", "ana", "a@b", "a b@c.com", "a@@b.com", "a@b.c", ".a@b.com",
                                 "a..b@c.com", "a@-b.com", "a@b.com\nBcc: x@y.com",
                                 "<a@b.com>", "a" * 65 + "@b.com", "a@" + "b" * 250 + ".com"])
def test_email_refuses(bad):
    email, err = v.email(bad)
    assert email is None and "valid contact email" in err


@pytest.mark.parametrize("typed,stored", [
    ("0917 123 4567", "09171234567"),
    ("0917-123-4567", "09171234567"),
    ("(0917) 123.4567", "09171234567"),
    ("+63 917 123 4567", "09171234567"),
    ("+1 (415) 555-0100", "+14155550100"),
    ("034 433 1234", "0344331234"),
])
def test_phone_accepts_and_normalises(typed, stored):
    assert v.phone(typed) == (stored, None)


@pytest.mark.parametrize("bad", ["", "call me", "123", "0917 123 4567 ext 2", "09171234567890123",
                                 "++639171234567", "=0917 123 4567", "0917/123/4567"])
def test_phone_refuses(bad):
    phone, err = v.phone(bad)
    assert phone is None and "valid contact phone" in err


def test_pretty_phone():
    assert v.pretty_phone("09171234567") == "0917 123 4567"
    assert v.pretty_phone("+14155550100") == "+14155550100"
    assert v.pretty_phone(None) == ""


@pytest.mark.parametrize("typed,ref", [("PK-ABCD2345", "PK-ABCD2345"), ("pk-abcd2345", "PK-ABCD2345"),
                                       ("abcd2345", "PK-ABCD2345"), ("PKABCD2345", "PK-ABCD2345"),
                                       (" PK - ABCD 2345 ", "PK-ABCD2345"), ("", None), ("PK-", None),
                                       ("<script>", None), ("PK-AB/../x", None), ("A" * 40, None)])
def test_ref_code(typed, ref):
    assert v.ref_code(typed) == ref


def test_to_int_bounds():
    assert v.to_int("12") == 12
    assert v.to_int(" 7 ", lo=1, hi=10) == 7
    assert v.to_int("0", 5, lo=1) == 5
    assert v.to_int("1e3", 5) == 5
    assert v.to_int("12.5", 5) == 5
    assert v.to_int(HUGE, 5) == 5
    assert v.to_int(str(v.MAX_ID + 1), 5) == 5
    assert v.to_int(None, 5) == 5


# ---- public registration ----

@pytest.mark.parametrize("field,value,msg", [
    ("p1_name", "", "player"),
    ("p1_name", "   ", "player"),
    ("p1_name", "!!!", "letter"),
    ("p1_name", "\u200b", "player"),
    ("p1_name", "<b>Ana</b>", "contain"),
    ("p1_name", "A" * 300, "at most"),
    ("p2_name", "", "partner"),
    ("p2_name", "???", "letter"),
    ("p2_name", "ana", "different names"),
    ("contact_email", "", "valid contact email"),
    ("contact_email", "ana", "valid contact email"),
    ("contact_email", "ana@example", "valid contact email"),
    ("contact_email", "a" * 300 + "@example.com", "valid contact email"),
    ("contact_phone", "", "valid contact phone"),
    ("contact_phone", "call me", "valid contact phone"),
    ("contact_phone", "123", "valid contact phone"),
    ("contact_phone", "1" * 40, "valid contact phone"),
])
def test_register_refuses_bad_input(client, db, event, field, value, msg):
    ev_id, dbl, _ = event
    r = post(client, f"/e/{ev_id}/register/{dbl}", team(**{field: value}))
    assert r.status_code == 200
    assert msg in r.get_data(as_text=True)
    assert db.list_registrations(ev_id) == []


def test_register_cleans_what_it_stores(client, db, event):
    ev_id, dbl, _ = event
    r = post(client, f"/e/{ev_id}/register/{dbl}",
             team(p1_name=" Ana\x00 \u200bCruz ", p2_name="Ben\r\nReyes",
                  contact_email=" Ana@Example.COM ", contact_phone="+63 917-111-2222"))
    assert r.status_code == 302
    row = db.list_registrations(ev_id)[0]
    assert (row["p1_name"], row["p2_name"]) == ("Ana Cruz", "Ben Reyes")
    assert (row["contact_email"], row["contact_phone"]) == ("Ana@example.com", "09171112222")


def test_register_survives_odd_form_shapes(client, db, event):
    ev_id, dbl, _ = event
    # repeated fields, unknown fields, missing fields: refused or handled, never a 500
    r = post(client, f"/e/{ev_id}/register/{dbl}",
             {**team(), "p1_name": ["Ana", "Eve"], "extra": "x", "status": "confirmed"})
    assert r.status_code == 302
    assert db.list_registrations(ev_id)[0]["status"] == "pending"
    r = post(client, f"/e/{ev_id}/register/{dbl}", {"consent": "1"})
    assert r.status_code == 200 and len(db.list_registrations(ev_id)) == 1


def test_pending_limit_cant_be_dodged_by_spacing(db, event):
    ev_id, _, sgl = event
    for i, phone in enumerate(["0917 123 4567", "0917-123-4567", "+63 917 123 4567"]):
        assert db.register(ev_id, sgl, f"P{i}", f"p{i}@example.com", phone)[1] is None
    ref, err = db.register(ev_id, sgl, "P4", "other@example.com", "(0917) 1234567")
    assert ref is None and "unpaid" in err


def test_names_are_escaped_on_pages(client, db, event):
    ev_id, dbl, _ = event
    ref, _ = db.register(ev_id, dbl, "Ana", "a@example.com", "0917 111 2222", "Bea")
    with db.engine().begin() as c:  # an older row stored before names were checked
        c.execute(db.registrations.update().where(db.registrations.c.ref == ref)
                  .values(p1_name="<script>alert(1)</script>"))
    page = client.get(f"/r/{ref}").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;" in page


# ---- status look-up ----

@pytest.mark.parametrize("ref", ["", "   ", "<script>", "PK-", "x" * 100, "PK-ABC/../../admin"])
def test_status_refuses_junk_codes(client, ref):
    r = post(client, "/status", {"ref": ref})
    assert r.status_code == 200 and "reference code" in r.get_data(as_text=True)


def test_odd_reference_urls_are_404(client):
    for url in ["/r/" + "A" * 500, "/r/%00", "/r/PK-%3Cscript%3E"]:
        assert client.get(url).status_code == 404


# ---- ids in links and forms ----

@pytest.mark.parametrize("url", [f"/e/{HUGE}", f"/e/1/register/{HUGE}", f"/e/1/bracket/{HUGE}",
                                 f"/qr/{HUGE}", "/e/-1", "/e/abc"])
def test_huge_or_odd_ids_are_404_not_500(client, event, url):
    assert client.get(url).status_code == 404


def test_admin_huge_ids_are_404_not_500(client, db, event):
    ev_id, dbl, _ = event
    login(client)
    assert client.get(f"/admin/e/{HUGE}").status_code == 404
    assert client.get(f"/admin/d/{HUGE}/bracket").status_code == 404
    assert post(client, f"/admin/d/{HUGE}", {"name": "X", "cap": "4", "fee": "0"}).status_code == 404
    assert post(client, f"/admin/reg/{HUGE}", {"action": "confirmed"}).status_code == 404
    assert post(client, f"/admin/d/{dbl}/m/{HUGE}", {"winner": "1"}).status_code == 404
    assert client.get(f"/admin/e/{ev_id}?div={HUGE}&status=<x>").status_code == 200
    r = post(client, f"/admin/e/{ev_id}/registrations",
             {"division_id": HUGE, "p1_name": "A", "contact_email": "a@example.com", "contact_phone": "0917 111 2222"})
    assert r.status_code == 302 and db.list_registrations(ev_id) == []
    r = post(client, "/admin/reg/1", {"action": "confirmed", "event_id": HUGE, "div_filter": HUGE})
    assert r.status_code == 302


# ---- admin: event form ----

@pytest.mark.parametrize("field,value,msg", [
    ("name", "   ", "name"),
    ("name", "\x00\u200b", "name"),
    ("name", "---", "name"),
    ("organizer", "...", "organizer"),
    ("organizer_contact", " \x00 ", "organizer"),
    ("hold_hours", "", "holds its slot"),
    ("hold_hours", "-5", "holds its slot"),
    ("hold_hours", "abc", "holds its slot"),
    ("hold_hours", "100000", "holds its slot"),
    ("payment_mode", "crypto", "how teams pay"),
    ("payment_note", " - ", "account name"),
])
def test_event_form_refuses_bad_input(client, db, field, value, msg):
    login(client)
    r = post(client, "/admin/events", event_form(**{field: value}))
    assert r.status_code == 400 and msg in r.get_data(as_text=True).lower()
    assert db.list_events() == []


def test_event_form_cleans_and_limits(client, db):
    login(client)
    r = post(client, "/admin/events", event_form(
        name="  Pikol\x00   Open ", venue="Gym\x07", event_date="Jan 25,\u200b 2027",
        payment_note="BPI 1234\r\n\r\n\r\n\r\nJuan\x00", organizer_contact=[f"0917 000 000{i}" for i in range(9)]))
    assert r.status_code == 302
    ev = db.list_events()[0]
    assert (ev["name"], ev["venue"], ev["event_date"]) == ("Pikol Open", "Gym", "Jan 25, 2027")
    assert ev["payment_note"] == "BPI 1234\n\nJuan"
    assert len(ev["organizer_contact"].splitlines()) == 6


def test_event_settings_refuse_bad_input_and_keep_old_values(client, db, event):
    ev_id, _, _ = event
    login(client)
    post(client, f"/admin/e/{ev_id}", event_form(name="\u200b", hold_hours="0"))
    assert db.get_event(ev_id)["name"] == "Pikol Open"


# ---- admin: divisions ----

@pytest.mark.parametrize("over", [
    {"name": ""}, {"name": "  "}, {"name": "!!"}, {"cap": "0"}, {"cap": "-3"}, {"cap": "abc"},
    {"cap": HUGE}, {"cap": "1001"}, {"cap": "2.5"}, {"fee": "-1"}, {"fee": ""}, {"fee": "1e9"},
    {"format": "triples"}, {"format": ""},
])
def test_new_division_refuses_bad_input(client, db, event, over):
    ev_id, _, _ = event
    login(client)
    data = {"name": "Women's 3.0", "format": "doubles", "cap": "8", "fee": "400", **over}
    post(client, f"/admin/e/{ev_id}/divisions", data)
    assert len(db.list_divisions(ev_id)) == 2


def test_division_cap_cant_drop_below_teams_holding_slots(client, db, event):
    ev_id, _, sgl = event
    for i in range(3):
        db.register(ev_id, sgl, f"P{i}", f"p{i}@example.com", f"0917 000 000{i}")
    login(client)
    r = post(client, f"/admin/d/{sgl}", {"name": "Open Singles", "cap": "2", "fee": "300"},
             follow_redirects=True)
    assert "go below 3" in r.get_data(as_text=True)
    assert db.get_division(sgl)["cap"] == 4
    post(client, f"/admin/d/{sgl}", {"name": "Open Singles", "cap": "3", "fee": "300"})
    assert db.get_division(sgl)["cap"] == 3


# ---- admin: add team ----

@pytest.mark.parametrize("over", [{"contact_phone": "abc"}, {"contact_email": "x"}, {"p1_name": "@@"},
                                  {"p2_name": ""}, {"division_id": "abc"}, {"division_id": "-1"}])
def test_admin_add_team_refuses_bad_input(client, db, event, over):
    ev_id, dbl, _ = event
    login(client)
    data = {"division_id": str(dbl), "p1_name": "Walk In", "p2_name": "Partner",
            "contact_email": "w@example.com", "contact_phone": "0917 000 0009", **over}
    post(client, f"/admin/e/{ev_id}/registrations", data)
    assert db.list_registrations(ev_id) == []


def test_admin_note_is_cleaned(client, db, event):
    ev_id, dbl, _ = event
    login(client)
    post(client, f"/admin/e/{ev_id}/registrations",
         {"division_id": dbl, "p1_name": "Walk In", "p2_name": "Partner", "contact_email": "w@example.com",
          "contact_phone": "0917 000 0009", "note": "Paid\x00 cash" + "!" * 900})
    note = db.list_registrations(ev_id)[0]["admin_note"]
    assert note.startswith("Paid cash") and len(note) <= 500


# ---- admin: registration actions ----

def test_reg_action_refuses_unknown_actions(client, db, event):
    ev_id, dbl, _ = event
    ref, _ = db.register(ev_id, dbl, "A", "a@example.com", "0917 000 0001", "B")
    rid = db.get_by_ref(ref)["id"]
    login(client)
    for action in ("expired", "deleted", "", "CONFIRMED"):
        post(client, f"/admin/reg/{rid}", {"action": action, "event_id": ev_id})
    assert db.get_by_ref(ref)["status"] == "pending"
    before = db.get_by_ref(ref)["hold_until"]
    post(client, f"/admin/reg/{rid}", {"action": "extend", "hours": "999999", "event_id": ev_id})
    hold = db.get_by_ref(ref)["hold_until"]
    assert (hold - before).total_seconds() < 25 * 3600  # out-of-range hours fall back to 24


# ---- admin: payment QR ----

@pytest.mark.parametrize("payload,name", [(b"", "qr.png"), (b"not an image", "qr.png"),
                                          (b"<svg onload=alert(1)>", "qr.svg"),
                                          (b"%PDF-1.4", "qr.pdf"), (b"MZ\x90\x00", "qr.exe")])
def test_qr_upload_refuses_non_images(client, db, event, payload, name):
    import io
    ev_id, _, _ = event
    login(client)
    post(client, f"/admin/e/{ev_id}/qr", {"qr": (io.BytesIO(payload), name)},
         content_type="multipart/form-data")
    assert db.get_event_qr(ev_id) is None


def test_qr_upload_refused_for_in_person_event(client, db):
    import io
    ev_id = db.add_event("Walk-in Cup", "", "", 24, None, "Org", "0917 111 2222", "in_person")
    login(client)
    post(client, f"/admin/e/{ev_id}/qr", {"qr": (io.BytesIO(PNG), "qr.png")},
         content_type="multipart/form-data")
    assert db.get_event_qr(ev_id) is None


# ---- admin: brackets ----

@pytest.fixture()
def bracket_div(db, event):
    ev_id, dbl, _ = event
    db.set_division(dbl, cap=8)
    for i in range(4):
        ref, err = db.register(ev_id, dbl, f"P{i}a", f"t{i}@example.com", f"0917 000 00{i:02d}", f"P{i}b")
        assert not err
        db.set_status(db.get_by_ref(ref)["id"], "confirmed")
    return dbl


@pytest.mark.parametrize("over", [{"format": "round_robin_x"}, {"format": ""}, {"format": "<x>"}])
def test_bracket_draw_refuses_unknown_formats(client, db, bracket_div, over):
    login(client)
    post(client, f"/admin/d/{bracket_div}/bracket", over)
    assert db.get_bracket(bracket_div) is None


def test_bracket_draw_survives_junk_seed_numbers(client, db, bracket_div):
    login(client)
    teams = db.confirmed_teams(bracket_div)
    seeds = {f"seed_{t['id']}": junk for t, junk in zip(teams, ["abc", HUGE, "-4", "2.5"])}
    r = post(client, f"/admin/d/{bracket_div}/bracket", {"format": "single_elim", **seeds})
    assert r.status_code == 302 and db.get_bracket(bracket_div) is not None


def test_match_result_refuses_bad_winner_and_cleans_score(client, db, bracket_div):
    login(client)
    post(client, f"/admin/d/{bracket_div}/bracket", {"format": "single_elim"})
    m = next(m for m in db.get_bracket(bracket_div)["matches"] if m["state"] == "ready")
    for winner in ("3", "0", "-1", "abc", HUGE, ""):
        post(client, f"/admin/d/{bracket_div}/m/{m['id']}", {"winner": winner, "g1_1": "11", "g1_2": "7"})
    m2 = next(x for x in db.get_bracket(bracket_div)["matches"] if x["id"] == m["id"])
    assert m2["winner"] is None
    for junk in ("１１", "+1", "1.0", "<b>", "1e3", "9" * 50, " "):
        post(client, f"/admin/d/{bracket_div}/m/{m['id']}", {"action": "score", "g1_1": junk, "g1_2": "7"})
    m2 = next(x for x in db.get_bracket(bracket_div)["matches"] if x["id"] == m["id"])
    assert m2["winner"] is None
    post(client, f"/admin/d/{bracket_div}/m/{m['id']}", {"winner": "1", "g1_1": " 11", "g1_2": "7 ",
                                                         "g2_1": "11", "g2_2": "9", "score": "x" * 100})
    m2 = next(x for x in db.get_bracket(bracket_div)["matches"] if x["id"] == m["id"])
    assert m2["winner"] == m2["team1"] and m2["score"] == "11-7, 11-9"


def test_bracket_match_from_another_division_is_refused(client, db, event, bracket_div):
    ev_id, _, sgl = event
    login(client)
    post(client, f"/admin/d/{bracket_div}/bracket", {"format": "single_elim"})
    m = next(m for m in db.get_bracket(bracket_div)["matches"] if m["state"] == "ready")
    post(client, f"/admin/d/{sgl}/m/{m['id']}", {"winner": "1"})
    m2 = next(x for x in db.get_bracket(bracket_div)["matches"] if x["id"] == m["id"])
    assert m2["winner"] is None


# ---- admin login ----

@pytest.mark.parametrize("nxt", ["//evil.example", "/admin/../evil", "/admin\\..\\evil", "https://evil.example",
                                 "/administrator", "/admin//evil.example", "javascript:alert(1)"])
def test_login_only_returns_to_admin_pages(client, nxt):
    r = post(client, f"/admin/login?next={nxt}", {"password": "letmein"})
    assert r.headers["Location"] == "/admin"


def test_login_returns_to_the_admin_page_asked_for(client, event):
    r = post(client, "/admin/login?next=/admin/e/1", {"password": "letmein"})
    assert r.headers["Location"] == "/admin/e/1"
