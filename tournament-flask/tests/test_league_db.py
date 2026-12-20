"""League data layer (db.py league functions)."""
import pytest

import league as lg

WIN = [(11, 5), (11, 7), (11, 9), (5, 11)]
NAMES = ["Dinks", "Smash", "Kitchen", "Lobsters", "Volley", "Spin", "Erne", "ATP"]


def roster(n, men=3, women=3):
    return [(f"{n} Man {'ABCDEFGHIJ'[j]}", "M") for j in range(men)] + \
           [(f"{n} Woman {'ABCDEFGHIJ'[j]}", "F") for j in range(women)]


def sign_up(db, lid, n, i, **kw):
    return db.register_league_team(lid, n, "Captain " + n, "cap%d@example.com" % i,
                                   "0917 555 00%02d" % i, kw.pop("players", None) or roster(n), **kw)


@pytest.fixture()
def league(db):
    lid = db.add_league("Pikol League S1", start_date="2027-01-08", is_open=1)
    for i, n in enumerate(NAMES):
        ref, err = sign_up(db, lid, n, i, by_admin=True, confirm=True)
        assert err is None and ref.startswith("PK-")
    team_ids = [t["id"] for t in db.league_teams_of(lid)]
    return lid, team_ids


def score_all_regular(db, lid, games=WIN):
    for t in db.league_overview(lid)["ties"]:
        if t["stage"] == "regular":
            assert db.record_tie(lid, t["id"], games) is None


def test_sign_up_flow(db):
    lid = db.add_league("L", is_open=1)
    ref, err = sign_up(db, lid, "Dinks", 1)
    assert err is None
    t = db.get_league_team_by_ref(ref)
    assert t["status"] == "pending" and len(t["players"]) == 6 and t["league"]["id"] == lid
    assert db.league_teams_of(lid) == []
    assert db.set_league_team_status(t["id"], "confirmed") is None
    assert [x["name"] for x in db.league_teams_of(lid)] == ["Dinks"]
    # same contact can't hold two pending teams; organizers can add anyway
    sign_up(db, lid, "Smash", 2)
    assert "waiting for approval" in sign_up(db, lid, "Kitchen", 2)[1]
    assert sign_up(db, lid, "Kitchen", 2, by_admin=True)[1] is None
    assert len(db.league_teams_of(lid, None)) == 3


def test_sign_up_rules(db):
    lid = db.add_league("L", is_open=1)
    assert "closed" in sign_up(db, db.add_league("Closed"), "Dinks", 1)[1]
    assert "roster needs fixing" in sign_up(db, lid, "A", 1, players=roster("A", 2, 3))[1]
    assert "at least 3 women" in sign_up(db, lid, "A", 1, players=roster("A", 5, 2))[1]
    assert "at most 10" in sign_up(db, lid, "A", 1, players=roster("A", 6, 5))[1]
    assert "twice" in sign_up(db, lid, "A", 1, players=roster("A") + [("A Man A", "M")])[1]
    assert "M or F" in sign_up(db, lid, "A", 1, players=roster("A") + [("Zed", "X")])[1]
    assert sign_up(db, lid, "A", 1, players=roster("A") + [("", "")] * 3)[1] is None
    assert "already uses" in sign_up(db, lid, "a", 2)[1]
    assert db.register_league_team(lid, "B", "Cap", "", "0917 555 0000", roster("B"))[1]
    assert db.register_league_team(lid, "<b>", "Cap", "a@b.co", "0917 555 0000", roster("B"))[1]


def test_ninth_team_cannot_be_approved(db, league):
    lid, ids = league
    teams = db.league_teams_of(lid)
    assert [t["num"] for t in teams] == [None] * 8
    assert all(t["problems"] == [] for t in teams)
    ref, _ = sign_up(db, lid, "Ninth", 20)
    nine = db.get_league_team_by_ref(ref)
    assert "already approved" in db.set_league_team_status(nine["id"], "confirmed")
    assert "already approved" in sign_up(db, lid, "Tenth", 21, by_admin=True, confirm=True)[1]
    assert db.set_league_team_status(nine["id"], "rejected") is None
    assert db.set_league_team_status(nine["id"], "nope") == "Unknown status."


def test_roster_edits(db):
    lid = db.add_league("L", roster_max=6, is_open=1)
    ref, _ = sign_up(db, lid, "Dinks", 1)
    tid = db.get_league_team_by_ref(ref)["id"]
    assert "at most 6" in db.add_league_player(tid, "Player G", "M")[1]
    pid = db.get_league_team_by_ref(ref)["players"][0]["id"]
    assert db.delete_league_player(tid, pid) is None
    assert db.add_league_player(tid, "Player G", "X")[1] == "Choose M or F."
    assert db.add_league_player(tid, "Player G", "M")[1] is None
    assert db.add_league_player(tid, "player g", "M")[1]
    assert db.set_league_team(tid, "Dinkers", paid1=True) is None
    assert db.get_league_team(tid)["paid1"] == 1


def test_schedule_needs_eight_teams(db):
    lid = db.add_league("L")
    sign_up(db, lid, "Dinks", 1, by_admin=True, confirm=True)
    sign_up(db, lid, "Smash", 2, by_admin=True)
    assert "needs 8 approved teams; this league has 1" in db.make_league_schedule(lid)


def test_schedule_and_locked_teams(db, league):
    lid, ids = league
    assert db.make_league_schedule(lid) is None
    ov = db.league_overview(lid)
    assert ov["regular_total"] == 56 and ov["regular_done"] == 0
    assert sorted(ov["weeks"]) == list(range(1, 8))
    assert db.make_league_schedule(lid)
    assert db.delete_league_team(ids[0])
    assert db.set_team_numbers(lid, list(reversed(ids)))
    assert db.set_league_team_status(ids[0], "withdrawn")
    teams = db.league_teams_of(lid)
    assert [t["num"] for t in teams] == list(range(1, 9))
    first = ov["weeks"][1][1]
    assert {(t["a"], t["b"]) for t in first} >= {(teams[0]["id"], teams[7]["id"])}


def test_team_numbers_before_schedule(db, league):
    lid, ids = league
    assert db.set_team_numbers(lid, ids[:3])
    assert db.set_team_numbers(lid, list(reversed(ids))) is None
    db.make_league_schedule(lid)
    assert db.league_teams_of(lid)[0]["id"] == ids[-1]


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
    db.save_team_logo(ids[1], b"png")
    assert db.league_teams_of(lid)[0]["has_logo"]
    db.delete_league(lid)
    assert db.get_team_logo(ids[1]) is None
    assert db.get_league(lid) is None and db.list_leagues() == []


def test_wipe_all_includes_league_tables(db, league):
    db.wipe_all()
    assert db.list_leagues() == []


def lineup_ids(db, lid, tie):
    teams = {t["id"]: t for t in db.league_teams_of(lid)}
    def pick(team, g):
        return [p["id"] for p in teams[team]["players"] if p["gender"] == g]
    out = {}
    for side in ("a", "b"):
        m, f = pick(tie[side], "M"), pick(tie[side], "F")
        out[side] = {"WD": f[:2], "MD": m[:2], "XA": [m[0], f[0]], "XB": [m[1], f[1]]}
    return {g: {"a": out["a"][g], "b": out["b"][g]} for g in lg.GAMES}


def test_lineups(db, league):
    lid, ids = league
    db.make_league_schedule(lid)
    tie = db.league_overview(lid)["ties"][0]
    lu = lineup_ids(db, lid, tie)
    assert db.record_tie(lid, tie["id"], WIN, lineups=lu) is None
    got = db.tie_lineups(lid)[tie["id"]]
    assert len(got["WD"][tie["a"]]) == 2 and set(got) == set(lg.GAMES)
    # a player already in a lineup stays on the roster
    pid = lu["WD"]["a"][0]
    assert "stay on the roster" in db.delete_league_player(tie["a"], pid)
    bad = dict(lu, WD={"a": lu["MD"]["a"], "b": lu["WD"]["b"]})
    assert "two women" in db.record_tie(lid, tie["id"], WIN, lineups=bad)
    bad = dict(lu, XB={"a": lu["XA"]["a"], "b": lu["XB"]["b"]})
    assert "only one mixed" in db.record_tie(lid, tie["id"], WIN, lineups=bad)
    bad = dict(lu, MD={"a": lu["MD"]["b"], "b": lu["MD"]["b"]})
    assert "team's roster" in db.record_tie(lid, tie["id"], WIN, lineups=bad)
    bad = dict(lu, MD={"a": [lu["MD"]["a"][0]] * 2, "b": lu["MD"]["b"]})
    assert "two different" in db.record_tie(lid, tie["id"], WIN, lineups=bad)
    # scores alone keep the lineup; an empty lineup clears it
    assert db.record_tie(lid, tie["id"], WIN) is None
    assert tie["id"] in db.tie_lineups(lid)
    assert db.record_tie(lid, tie["id"], WIN, lineups={}) is None
    assert tie["id"] not in db.tie_lineups(lid)
