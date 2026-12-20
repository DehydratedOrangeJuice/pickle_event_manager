"""Every league input field refuses bad data: public sign-up, league settings, team edits,
players, scores, lineups, deductions and deciders. The database's own checks back them up."""
import pytest
from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError

from test_app import login, post
from test_league_app import full, join_form, lid, league_form, roster_form  # noqa: F401 (fixtures)
from test_league_db import NAMES, sign_up


def teams(db, league_id):
    return db.league_teams_of(league_id, statuses=None)


# ------------------------------------------------------------------ public sign-up
@pytest.mark.parametrize("field, value", [
    ("team_name", ""), ("team_name", "   "), ("team_name", "!!!"), ("team_name", "x" * 61),
    ("team_name", "<script>"), ("team_name", "Team {x}"), ("team_name", "a=b"),
    ("contact_name", ""), ("contact_name", "1234"), ("contact_name", "x" * 101),
    ("contact_name", "Ana <b>"),
    ("contact_email", ""), ("contact_email", "not-an-email"), ("contact_email", "a@b"),
    ("contact_email", "a b@example.com"), ("contact_email", "x" * 250 + "@example.com"),
    ("contact_phone", ""), ("contact_phone", "12"), ("contact_phone", "call me"),
    ("contact_phone", "1" * 30),
    ("player_name_1", "<img src=x>"), ("player_name_1", "x" * 101), ("player_name_1", "12345"),
    ("player_gender_1", ""), ("player_gender_1", "X"), ("player_gender_1", "m"),
    ("player_gender_1", "Male"),
    ("player_name_2", "Dink Man A"),            # same player twice
    ("player_name_2", "dink man a"),            # same player twice, other case
])
def test_sign_up_refuses_bad_fields(client, db, lid, field, value):
    r = post(client, f"/league/{lid}/join", join_form(**{field: value}))
    assert r.status_code == 400, (field, value)
    assert teams(db, lid) == []


@pytest.mark.parametrize("men, women", [(2, 3), (3, 2), (2, 2), (0, 0), (5, 0)])
def test_sign_up_refuses_rosters_outside_the_rules(client, db, lid, men, women):
    d = join_form()
    for k in [k for k in d if k.startswith("player_")]:
        del d[k]
    d.update(roster_form("Dink", men, women))
    assert post(client, f"/league/{lid}/join", d).status_code == 400
    assert teams(db, lid) == []


def test_sign_up_reads_every_row_up_to_the_roster_maximum(client, db):
    big = db.add_league("Big", is_public=1, is_open=1, roster_min=12, roster_max=14,
                        min_men=6, min_women=6)
    d = join_form()
    for k in [k for k in d if k.startswith("player_")]:
        del d[k]
    d.update(roster_form("Dink", 6, 6))         # rows 1-12: more than the old 10-row limit
    r = post(client, f"/league/{big}/join", d)
    assert r.status_code == 302
    assert len(teams(db, big)[0]["players"]) == 12
    page = client.get(f"/league/{big}/join").get_data(as_text=True)
    assert 'name="player_name_14"' in page and 'name="player_name_15"' not in page


def test_sign_up_ignores_extra_rows_and_unknown_fields(client, db, lid):
    d = join_form(player_name_11="Sneaky Extra", player_gender_11="M", status="confirmed",
                  paid1="1", note="vip", league_id="999")
    assert post(client, f"/league/{lid}/join", d).status_code == 302
    t = teams(db, lid)[0]
    assert t["status"] == "pending" and not t["paid1"] and t["note"] is None
    assert "Sneaky Extra" not in [p["name"] for p in t["players"]]


def test_sign_up_cleans_what_it_stores(client, db, lid):
    d = join_form(team_name="  Dink\u200b  Dynasty\x00 ", contact_email=" ANA@Example.COM ",
                  contact_phone="+63 917 555 1234", player_name_1="  Dink   Man A ")
    assert post(client, f"/league/{lid}/join", d).status_code == 302
    t = teams(db, lid)[0]
    assert t["name"] == "Dink Dynasty"
    assert t["contact_email"].lower() == "ana@example.com" and " " not in t["contact_email"] and t["contact_phone"] == "09175551234"
    assert "Dink Man A" in [p["name"] for p in t["players"]]


def test_sign_up_without_csrf_or_with_honeypot_is_refused(client, db, lid):
    assert client.post(f"/league/{lid}/join", data=join_form()).status_code == 400
    assert post(client, f"/league/{lid}/join", join_form(website="http://spam")).status_code == 400
    assert teams(db, lid) == []


def test_sign_up_to_hidden_or_closed_league_is_refused(client, db):
    hidden = db.add_league("Hidden", is_open=1)
    closed = db.add_league("Closed", is_public=1)
    assert post(client, f"/league/{hidden}/join", join_form()).status_code == 404
    assert post(client, f"/league/{closed}/join", join_form()).status_code == 400
    assert teams(db, hidden) == teams(db, closed) == []


# ------------------------------------------------------------------ league settings
@pytest.mark.parametrize("over", [
    {"name": ""}, {"name": "   "}, {"name": "!!!"},
    {"start_date": "next week"}, {"start_date": "2027-02-30"}, {"start_date": "20270305"},
    {"start_date": "1999-12-31"}, {"start_date": "2101-01-01"}, {"start_date": "2027-W10-5"},
    {"round1_time": "soon"}, {"round1_time": "25:00"}, {"round2_time": "6:75 PM"},
    {"checkin_time": "<b>6</b>"},
    {"roster_min": "0"}, {"roster_min": "-1"}, {"roster_min": "abc"}, {"roster_min": "1.5"},
    {"roster_max": "21"}, {"roster_max": "99999999999999999999"}, {"roster_min": "12"},
    {"min_men": "-1"}, {"min_women": "21"}, {"min_men": "6", "min_women": "6"},
    {"fee": "-5"}, {"fee": "lots"}, {"fee": "10000001"}, {"fee": "1e5"},
])
def test_league_settings_refuse_bad_input(client, db, lid, over):
    login(client)
    before = db.get_league(lid)
    post(client, f"/admin/league/{lid}", league_form(**over))
    assert db.get_league(lid) == before, over
    n = len(db.list_leagues())
    assert post(client, "/admin/leagues", league_form(**over)).status_code == 400, over
    assert len(db.list_leagues()) == n


def test_league_settings_accept_and_tidy_good_input(client, db, lid):
    login(client)
    post(client, f"/admin/league/{lid}", league_form(
        name="  Season\u200b 2 ", start_date="2027-03-05", round1_time="6:30pm", round2_time="20:00",
        checkin_time="6 PM", roster_max="20", fee="", is_public="", prizes="<b>Big</b>"))
    lgr = db.get_league(lid)
    assert lgr["name"] == "Season 2" and lgr["start_date"] == "2027-03-05"
    assert (lgr["round1_time"], lgr["round2_time"], lgr["checkin_time"]) == ("6:30pm", "20:00", "6 PM")
    assert lgr["roster_max"] == 20 and lgr["fee"] == 0 and lgr["is_public"] == 0


def test_league_settings_flags_are_only_0_or_1(client, db, lid):
    login(client)
    post(client, f"/admin/league/{lid}", league_form(is_public="yes please", is_open="2"))
    lgr = db.get_league(lid)
    assert (lgr["is_public"], lgr["is_open"]) == (1, 1)


def test_league_settings_text_is_escaped_on_public_pages(client, db, lid):
    login(client)
    post(client, f"/admin/league/{lid}", league_form(
        venue="<script>alert(1)</script>", prizes="<img src=x onerror=alert(1)>",
        organizer="<b>Org</b>", fee_note="<i>x</i>", organizer_contact="javascript:alert(1)"))
    for url in (f"/league/{lid}", f"/league/{lid}/join"):
        page = client.get(url).get_data(as_text=True)
        assert "<script>alert(1)" not in page and "<img src=x" not in page
        assert "<b>Org</b>" not in page and 'href="javascript:' not in page


# ------------------------------------------------------------------ admin team actions
@pytest.fixture()
def team(db, lid):
    sign_up(db, lid, "Dinks", 1)
    return teams(db, lid)[0]


@pytest.mark.parametrize("over", [
    {"team_name": ""}, {"team_name": "<x>"}, {"team_name": "x" * 61},
    {"contact_email": "nope"}, {"contact_phone": "12"}, {"contact_name": "123"},
])
def test_admin_team_edit_refuses_bad_input(client, db, lid, team, over):
    login(client)
    d = {"action": "edit", "team_name": "Dinks", "contact_name": "Cap", "note": "ok", **over}
    post(client, f"/admin/league/{lid}/t/{team['id']}", d)
    assert db.get_league_team(team["id"])["name"] == "Dinks"
    assert db.get_league_team(team["id"])["note"] is None


def test_admin_team_note_is_cleaned_and_capped(client, db, lid, team):
    login(client)
    post(client, f"/admin/league/{lid}/t/{team['id']}",
         {"action": "edit", "team_name": "Dinks", "note": "a\x00b" + "x" * 900})
    note = db.get_league_team(team["id"])["note"]
    assert "\x00" not in note and len(note) <= 500


@pytest.mark.parametrize("status", ["", "approved", "CONFIRMED", "deleted", "<x>"])
def test_admin_team_status_refuses_unknown(client, db, lid, team, status):
    login(client)
    post(client, f"/admin/league/{lid}/t/{team['id']}", {"action": "status", "status": status})
    assert db.get_league_team(team["id"])["status"] == "pending"


@pytest.mark.parametrize("name, gender", [("", "M"), ("<b>", "F"), ("Ana", ""), ("Ana", "X"),
                                          ("x" * 101, "M"), ("Dinks Man A", "M")])
def test_admin_add_player_refuses_bad_input(client, db, lid, team, name, gender):
    login(client)
    post(client, f"/admin/league/{lid}/t/{team['id']}", {"action": "add_player", "name": name,
                                                          "gender": gender})
    assert len(teams(db, lid)[0]["players"]) == 6


def test_admin_cant_touch_a_team_or_player_of_another_league(client, db, lid, team):
    other = db.add_league("Other", is_open=1)
    sign_up(db, other, "Elsewhere", 2)
    foreign = teams(db, other)[0]
    login(client)
    assert post(client, f"/admin/league/{lid}/t/{foreign['id']}",
                {"action": "delete"}).status_code == 404
    pid = foreign["players"][0]["id"]
    post(client, f"/admin/league/{lid}/t/{team['id']}", {"action": "remove_player", "player_id": pid})
    assert len(teams(db, other)[0]["players"]) == 6


def test_logo_upload_refuses_non_images(client, db, lid, team):
    import io
    login(client)
    for payload, name in ((b"<svg onload=alert(1)>", "x.svg"), (b"GIF8", "x.gif"),
                          (b"MZ\x90\x00", "x.png"), (b"\x89PNG" + b"0" * (2 * 1024 * 1024), "big.png")):
        post(client, f"/admin/league/{lid}/t/{team['id']}",
             {"action": "logo", "logo": (io.BytesIO(payload), name)},
             content_type="multipart/form-data")
        assert db.get_team_logo(team["id"]) is None, name


# ------------------------------------------------------------------ scores, lineups, deductions
# 11-10 or 11-11 can stand (a game stopped at the time limit), so they aren't here.
@pytest.mark.parametrize("a, b", [("13", "10"), ("14", "12"), ("12", "9"), ("11", ""), ("-1", "11"),
                                  ("11.0", "5"), ("١١", "5"), ("abc", "5"), (" ", "5"),
                                  ("99999999999999999999", "1"), ("13", "13")])
def test_tie_scores_refuse_bad_input(client, db, full, a, b):
    login(client)
    tie = db.league_overview(full)["ties"][0]
    post(client, f"/admin/league/{full}/tie/{tie['id']}", {"wd_a": a, "wd_b": b})
    assert db.league_overview(full)["ties"][0]["games"][0] is None, (a, b)


def test_tie_of_another_league_is_refused(client, db, full):
    other = db.add_league("Other")
    login(client)
    tie = db.league_overview(full)["ties"][0]
    post(client, f"/admin/league/{other}/tie/{tie['id']}", {"wd_a": "11", "wd_b": "5"})
    assert db.league_overview(full)["ties"][0]["games"][0] is None


def test_lineups_must_come_from_the_rosters_and_fit_the_game(client, db, full):
    login(client)
    ov = db.league_overview(full)
    tie = ov["ties"][0]
    tl = {t["id"]: t for t in teams(db, full)}
    a_men = [p["id"] for p in tl[tie["team_a"]]["players"] if p["gender"] == "M"]
    a_women = [p["id"] for p in tl[tie["team_a"]]["players"] if p["gender"] == "F"]
    b_women = [p["id"] for p in tl[tie["team_b"]]["players"] if p["gender"] == "F"]
    url = f"/admin/league/{full}/tie/{tie['id']}"
    base = {"wd_a": "11", "wd_b": "5", "has_lineup": "1"}
    for lu in ({"lu_wd_a_1": a_men[0], "lu_wd_a_2": a_men[1]},          # men in women's doubles
               {"lu_wd_a_1": a_women[0], "lu_wd_a_2": a_women[0]},      # same player twice
               {"lu_wd_a_1": b_women[0], "lu_wd_a_2": b_women[1]},      # other team's players
               {"lu_wd_a_1": a_women[0]},                               # only one player
               {"lu_wd_a_1": "999999", "lu_wd_a_2": "abc"}):            # junk ids
        post(client, url, {**base, **{k: str(v) for k, v in lu.items()}})
        assert db.league_overview(full)["ties"][0]["games"][0] is None, lu
        assert db.tie_lineups(full) == {}


@pytest.mark.parametrize("over", [{"week": "0"}, {"week": "9"}, {"week": "x"}, {"points": "0"},
                                  {"points": "11"}, {"points": "-2"}, {"team_id": "0"},
                                  {"team_id": "999999"}])
def test_deductions_refuse_bad_input(client, db, full, over):
    login(client)
    tid = teams(db, full)[0]["id"]
    post(client, f"/admin/league/{full}/deductions",
         {"team_id": str(tid), "week": "2", "points": "1", **over})
    assert db.league_overview(full)["deductions"] == []


def test_deciders_refuse_foreign_or_repeated_teams(client, db, full):
    other = db.add_league("Other", is_open=1)
    sign_up(db, other, "Elsewhere", 9)
    foreign = teams(db, other)[0]["id"]
    mine = teams(db, full)[0]["id"]
    login(client)
    for winners in ([str(foreign)], [str(mine), str(mine)]):
        post(client, f"/admin/league/{full}/deciders", {"winner": winners})
        assert db.get_league(full)["deciders"] is None


def test_admin_league_posts_need_login_and_csrf(client, db, full):
    tie = db.league_overview(full)["ties"][0]
    for url, data in ((f"/admin/league/{full}", league_form()),
                      (f"/admin/league/{full}/tie/{tie['id']}", {"wd_a": "11", "wd_b": "5"}),
                      (f"/admin/league/{full}/delete", {"confirm": "Pikol League S1"})):
        assert post(client, url, data).status_code in (302, 401, 403)
    assert db.get_league(full) and db.league_overview(full)["ties"][0]["games"][0] is None
    login(client)
    assert client.post(f"/admin/league/{full}/delete",
                       data={"confirm": "Pikol League S1"}).status_code == 400
    assert db.get_league(full)


# ------------------------------------------------------------------ database checks
@pytest.mark.parametrize("table, row", [
    ("leagues", {"name": "x", "roster_min": 0, "roster_max": 10, "min_men": 3, "min_women": 3}),
    ("leagues", {"name": "x", "roster_min": 6, "roster_max": 21, "min_men": 3, "min_women": 3}),
    ("leagues", {"name": "x", "roster_min": 8, "roster_max": 6, "min_men": 3, "min_women": 3}),
    ("leagues", {"name": "x", "roster_min": 6, "roster_max": 6, "min_men": 4, "min_women": 3}),
    ("leagues", {"name": "x", "roster_min": 6, "roster_max": 10, "min_men": 3, "min_women": 3,
                 "fee": -1}),
    ("leagues", {"name": "x", "roster_min": 6, "roster_max": 10, "min_men": 3, "min_women": 3,
                 "is_public": 2}),
    ("league_teams", {"status": "approved"}),
    ("league_teams", {"num": 9}),
    ("league_teams", {"paid1": 5}),
    ("league_players", {"gender": "X"}),
    ("league_ties", {"wd_a": 14}),
    ("league_ties", {"xb_b": -1}),
    ("league_ties", {"week": 9}),
    ("league_lineups", {"game": "ZZ"}),
    ("league_deductions", {"week": 0}),
    ("league_deductions", {"points": 11}),
])
def test_database_refuses_out_of_range_values(db, full, table, row):
    t = db.meta.tables[table]
    tid = teams(db, full)[0]["id"]
    base = {
        "leagues": {},
        "league_teams": {"league_id": full, "name": "Z", "status": "pending"},
        "league_players": {"team_id": tid, "name": "Z", "gender": "M"},
        "league_ties": {"league_id": full, "week": 1, "round": 9, "court": 9, "stage": "regular"},
        "league_lineups": {"tie_id": 1, "game": "WD", "team_id": tid, "player_id": 1},
        "league_deductions": {"league_id": full, "team_id": tid, "week": 1, "points": 1},
    }[table]
    with pytest.raises(IntegrityError):
        with db.engine().begin() as c:
            c.execute(insert(t).values(**{**base, **row}))
    # the same row with good values goes in, so the check (not the base row) refused it
    if table != "leagues":
        with db.engine().begin() as c:
            c.execute(insert(t).values(**base))
            assert c.execute(select(t)).first()
