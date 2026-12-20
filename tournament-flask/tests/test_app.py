import re

import pytest

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def token(client):
    client.get("/status")
    with client.session_transaction() as s:
        return s["csrf_token"]


def post(client, url, data=None, **kw):
    data = dict(data or {})
    data.setdefault("csrf_token", token(client))
    return client.post(url, data=data, **kw)


def login(client, pw="letmein"):
    return post(client, "/admin/login", {"password": pw})


def event_form(**over):
    d = {"name": "New Cup", "event_date": "Mar 1", "venue": "Gym", "hold_hours": "48",
         "organizer": "Coach Mia", "organizer_contact": "0918 555 1234",
         "payment_mode": "bank_transfer", "payment_note": "BPI 1234 (Mia R.)"}
    d.update(over)
    return d


def team(**over):
    d = {"p1_name": "Ana", "p2_name": "Ben", "contact_email": "ana@example.com",
         "contact_phone": "0917 111 2222", "consent": "1"}
    d.update(over)
    return d


# ---- public ----

def test_home_lists_open_events_only(client, db, event):
    db.add_event("Closed Cup", "Feb", "Court B")
    closed = db.list_events()[0]["id"]
    db.set_event(closed, is_open=0)
    html = client.get("/").get_data(as_text=True)
    assert "Pikol Open" in html and "Closed Cup" not in html


def test_event_page_shows_slots_left(client, event):
    ev_id, _, _ = event
    html = client.get(f"/e/{ev_id}").get_data(as_text=True)
    assert "Mixed 3.5" in html and "2 left" in html


def test_register_flow_shows_ref_qr_and_hides_contact(client, db, event):
    ev_id, dbl, _ = event
    db.save_event_qr(ev_id, PNG)
    r = post(client, f"/e/{ev_id}/register/{dbl}", team())
    assert r.status_code == 302
    page = client.get(r.headers["Location"]).get_data(as_text=True)
    ref = re.search(r"PK-[A-Z0-9]{8}", page).group(0)
    assert "You&#39;re registered" in page or "You're registered" in page
    assert f"/qr/{ev_id}" in page and "GCash 0917" in page and "₱500" in page
    assert "ana@example.com" not in page and "0917 111 2222" not in page
    again = client.get(f"/r/{ref.lower()}").get_data(as_text=True)
    assert "Ana" in again and "registered" not in again.split("Reference code")[0].lower()


def test_status_lookup_redirects_and_adds_prefix(client, db, event):
    ev_id, _, sgl = event
    ref, _ = db.register(ev_id, sgl, "Solo", "s@example.com", "0918 000 1111")
    r = post(client, "/status", {"ref": ref[3:].lower()})
    assert r.headers["Location"].endswith(f"/r/{ref}")
    assert client.get("/r/PK-NOPE1234").status_code == 404


def test_register_needs_consent(client, db, event):
    ev_id, dbl, _ = event
    r = post(client, f"/e/{ev_id}/register/{dbl}", team(consent=""))
    assert r.status_code == 200 and "privacy notice" in r.get_data(as_text=True)
    assert db.list_divisions(ev_id)[0]["taken"] == 0


def test_register_shows_db_errors_and_keeps_input(client, event):
    ev_id, dbl, _ = event
    r = post(client, f"/e/{ev_id}/register/{dbl}", team(p2_name=""))
    html = r.get_data(as_text=True)
    assert "partner" in html and 'value="ana@example.com"' in html


def test_singles_ignores_partner(client, db, event):
    ev_id, _, sgl = event
    post(client, f"/e/{ev_id}/register/{sgl}", team(p2_name="Sneaky"))
    assert db.list_registrations(ev_id)[0]["p2_name"] is None


def test_honeypot_blocks_bots(client, db, event):
    ev_id, dbl, _ = event
    r = post(client, f"/e/{ev_id}/register/{dbl}", team(website="http://spam"))
    assert r.status_code == 400 and db.list_divisions(ev_id)[0]["taken"] == 0


def test_post_without_csrf_is_rejected(client, db, event):
    ev_id, dbl, _ = event
    r = client.post(f"/e/{ev_id}/register/{dbl}", data=team())
    assert r.status_code == 400 and db.list_divisions(ev_id)[0]["taken"] == 0
    r = client.post(f"/e/{ev_id}/register/{dbl}", data=dict(team(), csrf_token="forged"))
    assert r.status_code == 400


def test_register_rate_limit(client, db, event):
    ev_id, _, _ = event
    db.add_division(ev_id, "Big", "singles", 100, 0)
    big = db.list_divisions(ev_id)[-1]["id"]
    codes = [post(client, f"/e/{ev_id}/register/{big}",
                  team(contact_email=f"p{i}@example.com", contact_phone=f"0917 000 00{i:02d}")).status_code
             for i in range(11)]
    assert codes[:10] == [302] * 10 and codes[10] == 429


def test_pending_limit_per_contact(db, event):
    ev_id, _, sgl = event
    for i in range(3):
        assert db.register(ev_id, sgl, f"P{i}", "same@example.com", f"0917 000 000{i}")[1] is None
    ref, err = db.register(ev_id, sgl, "P4", "SAME@example.com", "0917 000 0099")
    assert ref is None and "unpaid" in err


def test_wrong_division_for_event_is_404(client, db, event):
    ev_id, dbl, _ = event
    other = db.add_event("Other", "", "")
    assert client.get(f"/e/{other}/register/{dbl}").status_code == 404


def test_ref_codes_are_long_and_readable(db, event):
    ev_id, _, sgl = event
    ref, _ = db.register(ev_id, sgl, "P", "p@example.com", "0917 000 1111")
    assert re.fullmatch(r"PK-[A-HJKMNP-Z2-9]{8}", ref)


# ---- admin ----

def test_admin_requires_login(client, event):
    ev_id, _, _ = event
    for url in ("/admin", f"/admin/e/{ev_id}", f"/admin/e/{ev_id}/export.csv"):
        r = client.get(url)
        assert r.status_code == 302 and "/admin/login" in r.headers["Location"]
    r = post(client, f"/admin/e/{ev_id}/divisions", {"name": "X", "format": "singles", "cap": 2, "fee": 0})
    assert r.status_code == 302 and "/admin/login" in r.headers["Location"]


def test_admin_login_wrong_password_then_lockout(client):
    for _ in range(5):
        assert "Wrong password" in login(client, "nope").get_data(as_text=True)
    assert login(client, "letmein").status_code == 429


def test_admin_login_works_and_ignores_offsite_next(client):
    r = post(client, "/admin/login?next=//evil.example", {"password": "letmein"})
    assert r.headers["Location"].endswith("/admin")
    assert client.get("/admin").status_code == 200


def test_admin_create_event_and_division(client, db):
    login(client)
    r = post(client, "/admin/events", event_form())
    ev_id = int(r.headers["Location"].rsplit("/", 1)[1])
    ev = db.get_event(ev_id)
    assert ev["hold_hours"] == 48 and ev["payment_note"] == "BPI 1234 (Mia R.)"
    assert (ev["organizer"], ev["organizer_contact"], ev["payment_mode"]) == ("Coach Mia", "0918 555 1234", "bank_transfer")
    post(client, f"/admin/e/{ev_id}/divisions", {"name": "Men's", "format": "doubles", "cap": "8", "fee": "600"})
    dv = db.list_divisions(ev_id)[0]
    assert (dv["name"], dv["cap"], dv["fee"], dv["format"]) == ("Men's", 8, 600, "doubles")
    post(client, f"/admin/d/{dv['id']}", {"name": "Men's A", "cap": "10", "fee": "650"})
    assert db.get_division(dv["id"])["cap"] == 10


def test_admin_rejects_bad_division_values(client, db, event):
    ev_id, _, _ = event
    login(client)
    post(client, f"/admin/e/{ev_id}/divisions", {"name": "Bad", "format": "league", "cap": "8", "fee": "0"})
    post(client, f"/admin/e/{ev_id}/divisions", {"name": "Bad", "format": "singles", "cap": "0", "fee": "0"})
    assert len(db.list_divisions(ev_id)) == 2


def test_admin_close_event(client, db, event):
    ev_id, dbl, _ = event
    login(client)
    post(client, f"/admin/e/{ev_id}", event_form(name="Pikol Open"))
    assert db.get_event(ev_id)["is_open"] == 0
    assert "closed" in client.get(f"/e/{ev_id}").get_data(as_text=True)


def test_admin_confirm_reject_extend(client, db, event):
    ev_id, dbl, _ = event
    ref, _ = db.register(ev_id, dbl, "A", "a@example.com", "0917 000 0001", "B")
    reg = db.get_by_ref(ref)
    login(client)
    page = client.get(f"/admin/e/{ev_id}").get_data(as_text=True)
    assert "a@example.com" in page  # admin sees the contact
    post(client, f"/admin/reg/{reg['id']}", {"action": "confirmed", "event_id": ev_id, "note": "GCash 123"})
    r = db.get_by_ref(ref)
    assert r["status"] == "confirmed" and r["admin_note"] == "GCash 123"
    post(client, f"/admin/reg/{reg['id']}", {"action": "rejected", "event_id": ev_id})
    assert db.get_by_ref(ref)["status"] == "rejected"
    post(client, f"/admin/reg/{reg['id']}", {"action": "extend", "hours": "24", "event_id": ev_id})
    assert db.get_by_ref(ref)["status"] == "pending"
    r = post(client, f"/admin/reg/{reg['id']}", {"action": "drop table", "event_id": ev_id})
    assert db.get_by_ref(ref)["status"] == "pending"


def test_admin_confirm_full_division_shows_error(client, db, event):
    ev_id, dbl, _ = event
    ref, _ = db.register(ev_id, dbl, "A", "a@example.com", "0917 000 0001", "B")
    reg = db.get_by_ref(ref)
    db.set_status(reg["id"], "rejected")
    db.register(ev_id, dbl, "C", "c@example.com", "0917 000 0002", "D")
    db.register(ev_id, dbl, "E", "e@example.com", "0917 000 0003", "F")
    login(client)
    r = post(client, f"/admin/reg/{reg['id']}", {"action": "confirmed", "event_id": ev_id}, follow_redirects=True)
    assert "full" in r.get_data(as_text=True).lower()
    assert db.get_by_ref(ref)["status"] == "rejected"


def test_qr_upload_validates_images(client, db, event):
    import io
    ev_id, _, _ = event
    login(client)
    post(client, f"/admin/e/{ev_id}/qr", {"qr": (io.BytesIO(b"<script>alert(1)</script>"), "x.png")},
         content_type="multipart/form-data")
    assert db.get_event_qr(ev_id) is None
    post(client, f"/admin/e/{ev_id}/qr", {"qr": (io.BytesIO(PNG), "qr.png")}, content_type="multipart/form-data")
    r = client.get(f"/qr/{ev_id}")
    assert r.status_code == 200 and r.mimetype == "image/png" and r.data == PNG
    post(client, f"/admin/e/{ev_id}/qr", {"remove": "1"})
    assert client.get(f"/qr/{ev_id}").status_code == 404


def test_no_site_wide_qr(client, db, event):
    ev_id, _, _ = event
    db.save_asset("qr", PNG)  # left over from an old version
    assert client.get(f"/qr/{ev_id}").status_code == 404
    login(client)
    assert post(client, "/admin/site-qr", {"remove": "1"}).status_code == 404
    assert "Site-wide" not in client.get("/admin").get_data(as_text=True)


@pytest.mark.parametrize("field,value,msg", [
    ("organizer", "", "organizer"),
    ("organizer_contact", " ", "organizer"),
    ("payment_mode", "", "how teams pay"),
    ("payment_mode", "crypto", "how teams pay"),
    ("payment_note", "", "account name"),
])
def test_event_form_requires_organizer_and_payment(client, db, field, value, msg):
    login(client)
    r = post(client, "/admin/events", event_form(**{field: value}))
    assert r.status_code == 400 and msg in r.get_data(as_text=True)
    assert 'value="Coach Mia"' in r.get_data(as_text=True) or field == "organizer"
    assert db.list_events() == []


def test_in_person_event_needs_no_details_and_has_no_qr(client, db):
    import io
    login(client)
    r = post(client, "/admin/events", event_form(payment_mode="in_person", payment_note=""))
    ev_id = int(r.headers["Location"].rsplit("/", 1)[1])
    assert "Payment QR" not in client.get(f"/admin/e/{ev_id}").get_data(as_text=True)
    post(client, f"/admin/e/{ev_id}/qr", {"qr": (io.BytesIO(PNG), "qr.png")}, content_type="multipart/form-data")
    assert db.get_event_qr(ev_id) is None
    db.add_division(ev_id, "Open", "singles", 4, 200)
    dv = db.list_divisions(ev_id)[0]["id"]
    r = post(client, f"/e/{ev_id}/register/{dv}", team())
    page = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "in person" in page and "/qr/" not in page and "Coach Mia" in page


def test_switching_event_to_in_person_drops_qr(client, db, event):
    ev_id, _, _ = event
    db.save_event_qr(ev_id, PNG)
    login(client)
    post(client, f"/admin/e/{ev_id}", event_form(payment_mode="in_person", is_open="1"))
    assert db.get_event_qr(ev_id) is None and db.get_event(ev_id)["is_open"] == 1


def test_public_pages_show_organizer_and_payment_mode(client, event):
    ev_id, _, _ = event
    html = client.get(f"/e/{ev_id}").get_data(as_text=True)
    assert "Pikol Club" in html and "0917 999 8888" in html and "Bank transfer" in html


def test_qr_upload_size_limit(client, db, event):
    import io
    ev_id, _, _ = event
    login(client)
    big = PNG + b"\x00" * (2 * 1024 * 1024)
    post(client, f"/admin/e/{ev_id}/qr", {"qr": (io.BytesIO(big), "qr.png")}, content_type="multipart/form-data")
    assert db.get_event_qr(ev_id) is None


def test_csv_export_neutralises_formulas(client, db, event):
    ev_id, dbl, _ = event
    # The forms refuse these names now, but older rows and notes can still hold them.
    ref, _ = db.register(ev_id, dbl, "Ana", "a@example.com", "0917 111 2222", "Bea")
    with db.engine().begin() as c:
        c.execute(db.registrations.update().where(db.registrations.c.ref == ref).values(
            p1_name="=HYPERLINK(\"http://x\")", p2_name="@B", contact_phone="+639171112222"))
    login(client)
    r = client.get(f"/admin/e/{ev_id}/export.csv")
    text = r.get_data(as_text=True)
    assert r.mimetype == "text/csv"
    assert "'=HYPERLINK" in text and "'+639171112222" in text and "'@B" in text


def test_logout_clears_admin(client):
    login(client)
    post(client, "/admin/logout")
    assert client.get("/admin").status_code == 302


def test_security_headers(client):
    r = client.get("/")
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["X-Content-Type-Options"] == "nosniff"


def test_event_page_links_back_to_events(client, event):
    ev_id, _, _ = event
    html = client.get(f"/e/{ev_id}").get_data(as_text=True)
    assert "All events" in html and 'href="/"' in html


def test_admin_event_filters_by_division_and_status(client, db, event):
    ev_id, dbl, sgl = event
    db.register(ev_id, dbl, "Ana", "ana@example.com", "0917 000 0001", "Bea")
    ref, _ = db.register(ev_id, sgl, "Cris", "cris@example.com", "0917 000 0002")
    db.set_status(db.get_by_ref(ref)["id"], "confirmed")
    login(client)
    page = client.get(f"/admin/e/{ev_id}").get_data(as_text=True)
    assert "ana@example.com" in page and "cris@example.com" in page
    assert "1 to review" in page  # the doubles division is flagged
    page = client.get(f"/admin/e/{ev_id}?div={sgl}").get_data(as_text=True)
    assert "cris@example.com" in page and "ana@example.com" not in page
    assert "pending (0)" in page and "All (1)" in page  # counts follow the division
    page = client.get(f"/admin/e/{ev_id}?div={dbl}&status=confirmed").get_data(as_text=True)
    assert "ana@example.com" not in page and "cris@example.com" not in page
    # an unknown division falls back to all divisions
    assert "ana@example.com" in client.get(f"/admin/e/{ev_id}?div=9999").get_data(as_text=True)


def test_admin_action_keeps_the_open_tabs(client, db, event):
    ev_id, dbl, _ = event
    ref, _ = db.register(ev_id, dbl, "Ana", "ana@example.com", "0917 000 0001", "Bea")
    login(client)
    r = post(client, f"/admin/reg/{db.get_by_ref(ref)['id']}",
             {"action": "confirmed", "event_id": ev_id, "div_filter": dbl, "status_filter": "pending"})
    assert f"div={dbl}" in r.headers["Location"] and "status=pending" in r.headers["Location"]


def test_admin_adds_a_team(client, db, event):
    ev_id, dbl, sgl = event
    db.set_event(ev_id, is_open=0)  # organizer can add while registration is closed
    login(client)
    r = post(client, f"/admin/e/{ev_id}/registrations",
             {"division_id": dbl, "p1_name": "Walk In", "p2_name": "Partner", "contact_email": "w@example.com",
              "contact_phone": "0917 000 0009", "note": "Paid cash", "paid": "1"})
    assert f"div={dbl}" in r.headers["Location"]
    reg = db.list_registrations(ev_id)[0]
    assert (reg["status"], reg["p2_name"], reg["admin_note"]) == ("confirmed", "Partner", "Paid cash")
    post(client, f"/admin/e/{ev_id}/registrations",
         {"division_id": sgl, "p1_name": "Solo", "p2_name": "ignored", "contact_email": "s@example.com",
          "contact_phone": "0917 000 0008"})
    solo = [x for x in db.list_registrations(ev_id) if x["p1_name"] == "Solo"][0]
    assert solo["status"] == "pending" and solo["p2_name"] is None
    # doubles still needs a partner, and a division from another event is refused
    post(client, f"/admin/e/{ev_id}/registrations",
         {"division_id": dbl, "p1_name": "Alone", "contact_email": "a@example.com", "contact_phone": "0917 000 0011"})
    other = db.add_event("Other", "", "", 24, "x", "Org", "1", "bank_transfer")
    other_div = db.add_division(other, "D", "singles", 4, 0)
    post(client, f"/admin/e/{ev_id}/registrations",
         {"division_id": other_div, "p1_name": "X", "contact_email": "x@example.com", "contact_phone": "0917 000 0012"})
    assert len(db.list_registrations(ev_id)) == 2 and not db.list_registrations(other)


def test_admin_add_team_respects_the_cap(client, db, event):
    ev_id, _, sgl = event
    db.set_division(sgl, cap=1)
    login(client)
    for name in ("One", "Two"):
        post(client, f"/admin/e/{ev_id}/registrations",
             {"division_id": sgl, "p1_name": name, "contact_email": f"{name}@example.com", "contact_phone": "0917 000 0013"})
    assert [r["p1_name"] for r in db.list_registrations(ev_id)] == ["One"]


def test_admin_shows_bracket_status_ready_ongoing_finished(client, db, event):
    ev_id, dbl, _ = event
    login(client)
    assert "Ready</span>" not in client.get(f"/admin/e/{ev_id}?div={dbl}").get_data(as_text=True)
    for i in range(2):
        ref, _ = db.register(ev_id, dbl, f"P{i}", f"p{i}@example.com", f"0917 000 000{i}", f"Q{i}")
        db.set_status(db.get_by_ref(ref)["id"], "confirmed")
    assert "Ready</span>" in client.get(f"/admin/e/{ev_id}?div={dbl}").get_data(as_text=True)
    db.create_bracket(dbl, "single_elim")
    page = client.get(f"/admin/e/{ev_id}?div={dbl}").get_data(as_text=True)
    assert "Ready</span>" not in page and "Ongoing</span>" in page
    final = db.get_bracket(dbl)["matches"][0]
    db.record_result(dbl, final["id"], 1)
    page = client.get(f"/admin/e/{ev_id}?div={dbl}").get_data(as_text=True)
    assert "Ongoing</span>" not in page and "Finished</span>" in page


def test_event_cards_show_a_big_date():
    from dates import date_block
    assert date_block("Jan 25, 2027") == {"top": "JAN", "big": "25", "bottom": "Mon"}
    assert date_block("Feb 27 2027, 8 AM")["big"] == "27"
    assert date_block("Every Thursday, 7 PM") == {"top": "EVERY", "big": "THU", "bottom": "weekly"}
    assert date_block("Sometime in March") is None and date_block(None) is None


def test_organizer_contacts_become_buttons():
    import contacts
    got = contacts.parse("0917 123 4567\nmia@example.com\nfacebook.com/pikolclub\n"
                         "https://www.instagram.com/pikol.bcd/\nm.me/pikolclub\nwa.me/639171234567\n"
                         "javascript:alert(1)\nAsk at the front desk")
    assert [c["kind"] for c in got] == ["phone", "email", "facebook", "instagram", "messenger",
                                        "whatsapp", "text", "text"]
    assert got[0]["href"] == "tel:09171234567" and got[2]["href"] == "https://facebook.com/pikolclub"
    assert got[3]["text"] == "pikol.bcd"
    assert all(c["href"] is None for c in got[6:])  # never a javascript: link
    assert contacts.join(["0917 1", " ", "a@example.com", "0917 1"]) == "0917 1\na@example.com"


def test_admin_event_with_several_contacts_and_a_qr(client, db):
    import io
    login(client)
    form = event_form()
    form["organizer_contact"] = ["0918 555 1234", "facebook.com/pikolclub", ""]
    form["qr"] = (io.BytesIO(PNG), "qr.png")
    r = post(client, "/admin/events", form, content_type="multipart/form-data")
    ev_id = int(r.headers["Location"].rsplit("/", 1)[1])
    assert db.get_event(ev_id)["organizer_contact"] == "0918 555 1234\nfacebook.com/pikolclub"
    assert db.has_event_qr(ev_id)
    page = client.get(f"/e/{ev_id}").get_data(as_text=True)
    assert 'href="https://facebook.com/pikolclub"' in page and 'href="tel:09185551234"' in page
    # a bad QR file stops the event from being created
    bad = event_form(name="Bad QR")
    bad["qr"] = (io.BytesIO(b"not an image"), "qr.png")
    r = post(client, "/admin/events", bad, content_type="multipart/form-data")
    assert r.status_code == 400 and all(e["name"] != "Bad QR" for e in db.list_events())


def test_demo_data_covers_every_bracket_state(client, db):
    import demo
    demo.seed()
    login(client)
    pages = "".join(client.get(f"/admin/e/{e['id']}").get_data(as_text=True) for e in db.list_events())
    for state in ("Ready</span>", "Ongoing</span>", "Finished</span>"):
        assert state in pages
    assert "@example.com" in pages and "Facebook" in client.get("/e/1").get_data(as_text=True)


def test_privacy_notice_without_a_contact_points_to_the_organizer(client):
    html = client.get("/privacy").get_data(as_text=True)
    assert "Contact the organizer listed on the event page" in html
    assert "National Privacy Commission" in html and "mailto:" not in html


def test_privacy_notice_shows_the_contact_from_the_environment(client, monkeypatch):
    monkeypatch.setenv("PRIVACY_CONTACT_NAME", "Juan Dela Cruz")
    monkeypatch.setenv("PRIVACY_CONTACT_EMAIL", "privacy@example.com")
    html = client.get("/privacy").get_data(as_text=True)
    assert "Juan Dela Cruz" in html and 'href="mailto:privacy@example.com"' in html


def test_privacy_notice_ignores_a_bad_contact_email(client, monkeypatch):
    monkeypatch.setenv("PRIVACY_CONTACT_EMAIL", "not an email<script>")
    html = client.get("/privacy").get_data(as_text=True)
    assert "mailto:" not in html and "<script>" not in html.split("<main")[1]
