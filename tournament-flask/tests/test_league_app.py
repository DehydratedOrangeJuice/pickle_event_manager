"""League pages: public site, team sign-up, status page and the league admin."""
import pytest

from test_app import login, post, token
from test_league_db import NAMES, WIN, roster, sign_up

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def roster_form(n="Team", men=3, women=3):
    d = {}
    for i, (name, g) in enumerate(roster(n, men, women), start=1):
        d[f"player_name_{i}"], d[f"player_gender_{i}"] = name, g
    return d


def join_form(**over):
    d = {"team_name": "Dink Dynasty", "contact_name": "Ana Cruz", "contact_email": "ana@example.com",
         "contact_phone": "0917 555 1234", "consent": "1", **roster_form("Dink")}
    d.update(over)
    return d


@pytest.fixture()
def lid(db):
    return db.add_league("Pikol League S1", start_date="2027-01-08", is_public=1, is_open=1,
                         prizes="Champion: P25,000")


@pytest.fixture()
def full(db, lid):
    for i, n in enumerate(NAMES):
        sign_up(db, lid, n, i, by_admin=True, confirm=True)
    db.make_league_schedule(lid)
    return lid


def test_hidden_league_is_404_and_no_header_link(client, db):
    hid = db.add_league("Secret")
    assert client.get(f"/league/{hid}").status_code == 404
    assert b">League<" not in client.get("/").data
    assert b'aria-label="Sections"' not in client.get("/").data  # no Events/Leagues switch yet
    assert client.get("/league").status_code == 200


def test_league_list_redirects_to_the_only_league(client, lid):
    r = client.get("/league")
    assert r.status_code == 302 and r.headers["Location"].endswith(f"/league/{lid}")
    assert b">League<" in client.get("/").data
    home = client.get("/").data.decode()
    assert 'aria-label="Sections"' in home and 'href="/league"' in home
    assert 'aria-label="Sections"' in client.get(f"/league/{lid}").get_data(as_text=True)


def test_public_pages_before_season(client, lid):
    r = client.get(f"/league/{lid}")
    assert r.status_code == 200 and b"0 of 8 spots filled" in r.data and b"P25,000" in r.data
    assert b"Sign up a team" in r.data
    for page in ("schedule", "teams", "join"):
        assert client.get(f"/league/{lid}/{page}").status_code == 200


def test_sign_up_and_status_page(client, db, lid):
    r = post(client, f"/league/{lid}/join", join_form())
    assert r.status_code == 302 and "/r/PK-" in r.headers["Location"]
    page = client.get(r.headers["Location"]).data
    assert b"Dink Dynasty is signed up" in page and b"Waiting for approval" in page
    assert b"ana@example.com" not in page and b"0917" not in page.replace(b"0917 000", b"")
    t = db.league_teams_of(lid, None)[0]
    assert t["status"] == "pending" and len(t["players"]) == 6
    # looked up again later: no thank-you banner, status still there
    again = client.get(r.headers["Location"]).data
    assert b"signed up" not in again and b"Dink Dynasty" in again


def test_sign_up_needs_consent_and_a_valid_roster(client, db, lid):
    assert post(client, f"/league/{lid}/join", join_form(consent="")).status_code == 400
    r = post(client, f"/league/{lid}/join", join_form(player_gender_1="F"))
    assert r.status_code == 400 and b"at least 3 men" in r.data
    assert post(client, f"/league/{lid}/join", join_form(website="bot")).status_code == 400
    assert db.league_teams_of(lid, None) == []


def test_sign_up_closed(client, db, lid):
    db.set_league(lid, is_open=0)
    r = post(client, f"/league/{lid}/join", join_form())
    assert r.status_code == 400 and b"closed" in r.data


def test_running_season_pages(client, db, full):
    lid = full
    tie = db.league_overview(lid)["weeks"][1][1][0]
    db.record_tie(lid, tie["id"], WIN)
    home = client.get(f"/league/{lid}").data
    assert b"Leaderboard" in home and b"Top 4 play for the title" in home and b"Week 1" in home
    assert b"Sign up a team" not in home
    sched = client.get(f"/league/{lid}/schedule").data
    assert sched.count(b'id="week-') == 8
    teams = client.get(f"/league/{lid}/teams").data
    assert b"Dinks Man A" in teams and b"cap0@example.com" not in teams


def test_logo_only_for_approved_teams(client, db, lid):
    ref, _ = sign_up(db, lid, "Dinks", 1)
    t = db.get_league_team_by_ref(ref)
    db.save_team_logo(t["id"], PNG)
    assert client.get(f"/league/logo/{t['id']}").status_code == 404
    db.set_league_team_status(t["id"], "confirmed")
    r = client.get(f"/league/logo/{t['id']}")
    assert r.status_code == 200 and r.mimetype == "image/png"
    assert b"league/logo" in client.get(f"/league/{lid}").data


def test_admin_league_pages_need_login(client, lid):
    for url in ("/admin/leagues", f"/admin/league/{lid}"):
        assert client.get(url).status_code == 302
    assert post(client, "/admin/leagues", {"name": "X"}).status_code == 302


def league_form(**over):
    d = {"name": "Season 2", "start_date": "2027-03-05", "roster_min": "6", "roster_max": "10",
         "min_men": "3", "min_women": "3", "fee": "15000", "is_public": "1",
         "organizer_contact": "0917 000 1001\nfacebook.com/example"}
    d.update(over)
    return d


def test_admin_create_and_edit_league(client, db):
    login(client)
    assert b"+ New league" in client.get("/admin/leagues").data
    r = post(client, "/admin/leagues", league_form())
    assert r.status_code == 302
    lg_row = db.list_leagues()[0]
    assert lg_row["roster_max"] == 10 and lg_row["organizer_contact"].count("\n") == 1
    for bad in ({"name": ""}, {"start_date": "next week"}, {"roster_min": "12"},
                {"min_men": "6", "min_women": "6"}):
        assert post(client, "/admin/leagues", league_form(**bad)).status_code == 400
    post(client, f"/admin/league/{lg_row['id']}", league_form(name="Season 2b", is_open="1"))
    assert db.get_league(lg_row["id"])["is_open"] == 1
    for tab in ("teams", "scores", "standings"):
        assert client.get(f"/admin/league/{lg_row['id']}?tab={tab}").status_code == 200
    post(client, f"/admin/league/{lg_row['id']}/delete", {"confirm": "wrong"})
    assert db.get_league(lg_row["id"])
    post(client, f"/admin/league/{lg_row['id']}/delete", {"confirm": "Season 2b"})
    assert db.get_league(lg_row["id"]) is None


def test_admin_team_actions(client, db, lid):
    login(client)
    ref, _ = sign_up(db, lid, "Dinks", 1)
    tid = db.get_league_team_by_ref(ref)["id"]
    url = f"/admin/league/{lid}/t/{tid}"
    page = client.get(f"/admin/league/{lid}?tab=teams").data
    assert b"Waiting for approval (1)" in page and b"cap1@example.com" in page
    post(client, url, {"action": "status", "status": "confirmed"})
    assert db.get_league_team(tid)["status"] == "confirmed"
    post(client, url, {"action": "edit", "team_name": "Dinkers", "contact_name": "Cap",
                       "contact_email": "c@example.com", "contact_phone": "0917 555 0000",
                       "paid1": "1"})
    t = db.get_league_team(tid)
    assert t["name"] == "Dinkers" and t["paid1"] == 1 and t["paid2"] == 0
    post(client, url, {"action": "add_player", "name": "New Guy", "gender": "M"})
    players = db.get_league_team_by_ref(ref)["players"]
    assert "New Guy" in [p["name"] for p in players]
    pid = next(p["id"] for p in players if p["name"] == "New Guy")
    post(client, url, {"action": "remove_player", "player_id": str(pid)})
    assert len(db.get_league_team_by_ref(ref)["players"]) == 6
    from io import BytesIO
    client.post(url, data={"action": "logo", "csrf_token": token(client),
                           "logo": (BytesIO(PNG), "logo.png")}, content_type="multipart/form-data")
    assert db.get_team_logo(tid) == PNG
    client.post(url, data={"action": "logo", "csrf_token": token(client),
                           "logo": (BytesIO(b"<svg/>"), "x.svg")}, content_type="multipart/form-data")
    assert db.get_team_logo(tid) == PNG
    post(client, url, {"action": "logo", "remove": "1"})
    assert db.get_team_logo(tid) is None
    # another league's team id is a 404
    other = db.add_league("Other")
    assert post(client, f"/admin/league/{other}/t/{tid}", {"action": "delete"}).status_code == 404
    post(client, url, {"action": "delete"})
    assert db.get_league_team(tid) is None


def test_admin_add_team_and_schedule(client, db, lid):
    login(client)
    for i, n in enumerate(NAMES):
        post(client, f"/admin/league/{lid}/teams",
             {"team_name": n, "contact_name": "Cap " + n, "contact_email": f"c{i}@example.com",
              "contact_phone": f"0917 555 00{i:02d}", "confirm": "1", **roster_form(n)})
    assert len(db.league_teams_of(lid)) == 8
    assert b"Make schedule" in client.get(f"/admin/league/{lid}?tab=teams").data
    post(client, f"/admin/league/{lid}/schedule", {"shuffle": "1"})
    ov = db.league_overview(lid)
    assert ov["regular_total"] == 56
    page = client.get(f"/admin/league/{lid}").data   # opens on Scores now
    assert b"Save scores" in page and b"Lineups" in page
    post(client, f"/admin/league/{lid}/schedule", {"action": "delete"})
    assert db.league_overview(lid)["regular_total"] == 56   # needs the confirm box
    post(client, f"/admin/league/{lid}/schedule", {"action": "delete", "confirm": "1"})
    assert db.league_overview(lid)["regular_total"] == 0


def test_admin_scores_lineups_deductions_and_playoffs(client, db, full):
    from test_league_db import lineup_ids
    lid = full
    login(client)
    ov = db.league_overview(lid)
    tie = ov["ties"][0]
    form = {"wd_a": "11", "wd_b": "5", "md_a": "11", "md_b": "7", "xa_a": "11", "xa_b": "9",
            "xb_a": "5", "xb_b": "11", "week": "1", "has_lineup": "1"}
    for g, sides in lineup_ids(db, lid, tie).items():
        for side, ids in sides.items():
            for n, pid in enumerate(ids, start=1):
                form[f"lu_{g.lower()}_{side}_{n}"] = str(pid)
    r = post(client, f"/admin/league/{lid}/tie/{tie['id']}", form)
    assert r.status_code == 302 and f"#tie-{tie['id']}" in r.headers["Location"]
    assert db.league_overview(lid)["ties"][0]["summary"]["lp_a"] == 4
    assert len(db.tie_lineups(lid)[tie["id"]]) == 4
    page = client.get(f"/admin/league/{lid}?tab=scores&week=1").data
    assert b"(recorded)" in page
    # bad scores flash an error and change nothing
    post(client, f"/admin/league/{lid}/tie/{tie['id']}", dict(form, wd_a="15", has_lineup=""))
    assert db.league_overview(lid)["ties"][0]["games"][0] == (11, 5)
    post(client, f"/admin/league/{lid}/tie/{tie['id']}", dict(form, wd_b="", has_lineup=""))
    assert db.league_overview(lid)["ties"][0]["games"][0] == (11, 5)
    # deductions
    post(client, f"/admin/league/{lid}/deductions",
         {"team_id": str(tie["a"]), "week": "1", "points": "1", "note": "No volunteer"})
    ded = db.league_overview(lid)["deductions"]
    assert len(ded) == 1
    assert b"No volunteer" in client.get(f"/admin/league/{lid}?tab=standings").data
    post(client, f"/admin/league/{lid}/deductions", {"action": "delete", "deduction_id": str(ded[0]["id"])})
    assert db.league_overview(lid)["deductions"] == []
    # playoffs need every regular tie
    post(client, f"/admin/league/{lid}/playoffs", {})
    assert not db.league_overview(lid)["has_playoffs"]
    for t in db.league_overview(lid)["ties"]:
        db.record_tie(lid, t["id"], WIN)
    ov = db.league_overview(lid)
    if ov["needs_decider"]:
        page = client.get(f"/admin/league/{lid}?tab=standings").data
        assert b"level on every tiebreaker" in page
        winners = [str(t) for g in ov["needs_decider"] for t in g]
        client.post(f"/admin/league/{lid}/deciders",
                    data={"winner": winners, "csrf_token": token(client)})
    post(client, f"/admin/league/{lid}/playoffs", {})
    ov = db.league_overview(lid)
    assert ov["has_playoffs"]
    semi = ov["weeks"][8][1][0]
    post(client, f"/admin/league/{lid}/tie/{semi['id']}",
         {"wd_a": "11", "wd_b": "9", "md_a": "11", "md_b": "9", "xa_a": "9", "xa_b": "11",
          "xb_a": "9", "xb_b": "11", "decider": str(semi["b"]), "week": "8"})
    assert db.league_overview(lid)["weeks"][8][2][0]["a"] == semi["b"]
    assert b"Championship" in client.get(f"/league/{lid}/schedule").data
