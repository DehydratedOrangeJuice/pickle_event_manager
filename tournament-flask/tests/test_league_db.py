"""League data layer (db.py league functions)."""
import pytest

import league as lg

WIN = [(11, 5), (11, 7), (11, 9), (5, 11)]
NAMES = ["Dinks", "Smash", "Kitchen", "Lobsters", "Volley", "Spin", "Erne", "ATP"]


@pytest.fixture()
def league(db):
    lid = db.add_league("Pikol League S1", start_date="2027-01-08")
    team_ids = []
    for i, n in enumerate(NAMES):
        tid, err = db.add_league_team(lid, n, "Captain " + n, "cap%d@example.com" % i,
                                      "0917 555 00%02d" % i)
        assert err is None
        for j in range(3):
            assert db.add_league_player(tid, f"{n} Man {'ABC'[j]}", "M")[1] is None
            assert db.add_league_player(tid, f"{n} Woman {'ABC'[j]}", "F")[1] is None
        team_ids.append(tid)
    return lid, team_ids


def score_all_regular(db, lid, games=WIN):
    for t in db.league_overview(lid)["ties"]:
        if t["stage"] == "regular":
            assert db.record_tie(lid, t["id"], games) is None


def test_teams_get_numbers_and_ninth_is_refused(db, league):
    lid, ids = league
    teams = db.league_teams_of(lid)
    assert [t["num"] for t in teams] == list(range(1, 9))
    assert all(t["problems"] == [] for t in teams)
    assert db.add_league_team(lid, "Ninth")[1]


def test_team_rules(db):
    lid = db.add_league("L")
    tid, _ = db.add_league_team(lid, "Dinks")
    assert db.add_league_team(lid, "dinks")[1] == "Another team already has that name."
    assert db.add_league_team(lid, "  ")[1]
    assert db.add_league_team(lid, "X", contact_email="nope")[1]
    assert db.add_league_player(tid, "Ana", "X")[1] == "Choose M or F."
    assert db.add_league_player(tid, "Ana", "F")[1] is None
    assert db.add_league_player(tid, "ana", "F")[1]
    team = db.league_teams_of(lid)[0]
    assert "1 of at least 6 players" in team["problems"]


def test_roster_maximum(db):
    lid = db.add_league("L", roster_max=6)
    tid, _ = db.add_league_team(lid, "Dinks")
    for i in range(6):
        assert db.add_league_player(tid, f"Player {'ABCDEF'[i]}", "MF"[i % 2])[1] is None
    assert "at most 6" in db.add_league_player(tid, "Player G", "M")[1]


def test_schedule_needs_eight_teams(db):
    lid = db.add_league("L")
    db.add_league_team(lid, "Dinks")
    assert "needs 8 teams" in db.make_league_schedule(lid)


def test_schedule_and_locked_teams(db, league):
    lid, ids = league
    assert db.make_league_schedule(lid) is None
    ov = db.league_overview(lid)
    assert ov["regular_total"] == 56 and ov["regular_done"] == 0
    assert sorted(ov["weeks"]) == list(range(1, 8))
    assert db.make_league_schedule(lid)
    assert db.delete_league_team(ids[0])
    assert db.set_team_numbers(lid, list(reversed(ids)))
    first = ov["weeks"][1][1]
    assert {(t["a"], t["b"]) for t in first} >= {(ids[0], ids[7])}


def test_shuffle_renumbers(db, league):
    lid, ids = league
    assert db.make_league_schedule(lid, shuffle=True) is None
    assert sorted(t["num"] for t in db.league_teams_of(lid)) == list(range(1, 9))


def test_record_tie_and_standings(db, league):
    lid, ids = league
    db.make_league_schedule(lid)
    tie = db.league_overview(lid)["weeks"][1][1][0]
    assert db.record_tie(lid, tie["id"], [(11, 9), (11, 7), (8, 11), (8, 9)]) is None
    ov = db.league_overview(lid)
    row = {r["team"]: r for r in ov["standings"]}
    assert (row[tie["a"]]["points"], row[tie["b"]]["points"]) == (3, 2)
    assert ov["standings"][0]["team"] == tie["a"]
    assert ov["regular_done"] == 1


def test_bad_scores_refused(db, league):
    lid, _ = league
    db.make_league_schedule(lid)
    tie = db.league_overview(lid)["ties"][0]
    assert "Women's Doubles" in db.record_tie(lid, tie["id"], [(15, 3), None, None, None])
    assert db.record_tie(lid, tie["id"], [None] * 3)
    assert db.record_tie(lid, 999999, [None] * 4) == "Tie not found."
    other = db.add_league("Other")
    assert db.record_tie(other, tie["id"], [None] * 4) == "Tie not found."


def test_deductions(db, league):
    lid, ids = league
    assert db.add_league_deduction(lid, ids[0], 1, 1, "No volunteer") is None
    assert db.add_league_deduction(lid, ids[0], 9, 1)
    other = db.add_league("Other")
    assert db.add_league_deduction(other, ids[0], 1) == "Team not found."
    ov = db.league_overview(lid)
    row = {r["team"]: r for r in ov["standings"]}
    assert row[ids[0]]["points"] == -1
    db.delete_league_deduction(lid, ov["deductions"][0]["id"])
    assert db.league_overview(lid)["deductions"] == []


def test_playoffs_flow(db, league):
    lid, ids = league
    db.make_league_schedule(lid)
    assert "still need" in db.make_playoffs(lid)
    score_all_regular(db, lid)
    # every tie won 4-1 by team a: standings decide by points, some may be level
    ov = db.league_overview(lid)
    if ov["needs_decider"]:
        assert "deciding game" in db.make_playoffs(lid)
        order = [t for g in ov["needs_decider"] for t in g]
        assert db.set_league_deciders(lid, order) is None
    assert db.make_playoffs(lid) is None
    ov = db.league_overview(lid)
    seeds = [r["team"] for r in ov["standings"]]
    r1 = ov["weeks"][8][1]
    assert [(t["a"], t["b"]) for t in r1] == [(seeds[0], seeds[3]), (seeds[1], seeds[2]),
                                               (seeds[4], seeds[7]), (seeds[5], seeds[6])]
    assert all(t["a"] is None for t in ov["weeks"][8][2])
    # regular season is frozen now
    reg = ov["ties"][0]
    assert "Remove the playoffs" in db.record_tie(lid, reg["id"], WIN)
    for t in r1:
        assert db.record_tie(lid, t["id"], WIN) is None
    r2 = db.league_overview(lid)["weeks"][8][2]
    assert [(t["a"], t["b"]) for t in r2] == [(seeds[0], seeds[1]), (seeds[3], seeds[2]),
                                               (seeds[4], seeds[5]), (seeds[7], seeds[6])]
    assert db.record_tie(lid, r2[0]["id"], WIN) is None
    # changing a semifinal winner now is refused; the same winner is fine
    lose = [(5, 11)] * 4
    assert "round 2 tie" in db.record_tie(lid, r1[0]["id"], lose)
    assert db.record_tie(lid, r1[0]["id"], [(11, 0)] * 4) is None
    assert db.league_overview(lid)["places"][1] == seeds[0]
    assert db.delete_playoffs(lid)


def test_playoff_decider(db, league):
    lid, ids = league
    db.make_league_schedule(lid)
    score_all_regular(db, lid)
    ov = db.league_overview(lid)
    db.set_league_deciders(lid, [t for g in ov["needs_decider"] for t in g])
    db.make_playoffs(lid)
    semi = db.league_overview(lid)["weeks"][8][1][0]
    level = [(11, 9), (11, 9), (9, 11), (9, 11)]
    assert db.record_tie(lid, semi["id"], level) is None
    assert db.league_overview(lid)["weeks"][8][2][0]["a"] is None
    assert db.record_tie(lid, semi["id"], level, decider=semi["b"]) is None
    assert db.league_overview(lid)["weeks"][8][2][0]["a"] == semi["b"]
    assert db.record_tie(lid, semi["id"], level, decider=12345) == "Pick one of the two teams."
    reg = db.league_overview(lid)["ties"][0]
    assert db.record_tie(lid, reg["id"], level, decider=reg["a"])


def test_delete_schedule_and_league(db, league):
    lid, ids = league
    db.make_league_schedule(lid)
    tie = db.league_overview(lid)["ties"][0]
    db.record_tie(lid, tie["id"], [(11, 3), None, None, None])
    assert db.delete_league_schedule(lid)
    db.record_tie(lid, tie["id"], [None] * 4)
    assert db.delete_league_schedule(lid) is None
    assert db.delete_league_team(ids[0]) is None
    db.delete_league(lid)
    assert db.get_league(lid) is None and db.list_leagues() == []


def test_wipe_all_includes_league_tables(db, league):
    db.wipe_all()
    assert db.list_leagues() == []
