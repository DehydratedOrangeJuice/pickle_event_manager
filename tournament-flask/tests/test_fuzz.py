"""Throw random junk at every route, logged in and not: nothing may answer with a server error."""
import random

import pytest

JUNK = ["", "0", "-1", "1", "2", "3", "99999999999999999999", "abc", "\x00", "<script>", "a" * 5000,
        "1.5", " 3 ", "１２", "é漢字", "+63 917 123 4567", "a@b.co", "confirmed", "pending", "rejected",
        "extend", "clear", "score", "bank_transfer", "in_person", "single_elim", "double_elim", "round_robin",
        "double_round_robin", "11", "12-10",
        "doubles", "singles", "M", "F", "2027-01-08", "withdrawn", "add_player", "remove_player",
        "edit", "delete", "logo", "status", "teams", "scores", "standings", "13", "8", "6:30 PM",
        "25:99", "2027-W10-5", "20", "21"]
FIELDS = ["name", "event_date", "venue", "hold_hours", "organizer", "organizer_contact", "payment_mode",
          "payment_note", "is_open", "cap", "fee", "format", "division_id", "p1_name", "p2_name",
          "contact_email", "contact_phone", "paid", "note", "action", "hours", "event_id", "div_filter",
          "status_filter", "winner", "score", "g1_1", "g1_2", "g2_1", "g2_2", "g3_1", "g3_2", "shuffle", "confirm", "remove", "consent", "ref", "seed_1",
          "password", "team_name", "contact_name", "player_name_1", "player_gender_1", "player_name_2",
          "player_gender_2", "wd_a", "wd_b", "md_a", "xa_b", "decider", "has_lineup", "lu_wd_a_1",
          "lu_xa_b_2", "team_id", "week", "points", "deduction_id", "player_id", "gender", "start_date",
          "roster_min", "roster_max", "min_men", "min_women", "is_public", "prizes", "fee_note",
          "round1_time", "round2_time", "checkin_time", "player_name_11", "player_gender_11", "paid1", "paid2"]
IDS = ["1", "2", "3", "5", "50", "0", "2147483647"]


@pytest.mark.parametrize("as_admin", [False, True])
def test_random_requests_never_crash(app, db, as_admin):
    import app as appmod
    import demo
    list(demo.seed())
    for lim in (appmod.register_limiter, appmod.lookup_limiter, appmod.login_limiter):
        lim.limit = 10**9
    app.config["PROPAGATE_EXCEPTIONS"] = False
    client = app.test_client()
    client.get("/status")
    if as_admin:
        import security as sec
        with client.session_transaction() as s:
            s["admin"] = sec.admin_stamp(app.config["ADMIN_PASSWORD"], app.config["SECRET_KEY"])
    assert (client.get("/admin").status_code == 200) == as_admin
    with client.session_transaction() as s:
        tok = s["csrf_token"]
    rules = [r for r in app.url_map.iter_rules() if r.endpoint not in ("static", "admin_logout")]
    rnd = random.Random(7 + as_admin)
    for _ in range(700):
        rule = rnd.choice(rules)
        url = rule.rule
        for arg in rule.arguments:
            val = rnd.choice(["PK-ABCD2345", "x" * 30, "pk-"]) if arg == "ref" else rnd.choice(IDS)
            url = url.replace(f"<int:{arg}>", val).replace(f"<{arg}>", val)
        if "POST" in rule.methods and (rnd.random() < 0.7 or "GET" not in rule.methods):
            data = {f: rnd.choice(JUNK) for f in rnd.sample(FIELDS, rnd.randint(0, 12))}
            data["csrf_token"] = tok
            resp = client.post(url, data=data)
        else:
            qs = {k: rnd.choice(JUNK) for k in rnd.sample(["div", "status", "next", "tab", "week"], 3)}
            resp = client.get(url, query_string=qs)
        assert resp.status_code < 500, (url, resp.status_code)
