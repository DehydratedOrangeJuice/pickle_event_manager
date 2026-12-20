import random
from collections import Counter

import pytest

import brackets as bk
from test_app import login, post


# ---- pure bracket logic ----

def test_seed_order_keeps_top_seeds_apart():
    assert bk.seed_order(2) == [1, 2]
    assert bk.seed_order(4) == [1, 4, 2, 3]
    assert bk.seed_order(8) == [1, 8, 4, 5, 2, 7, 3, 6]


def test_top_seeds_get_the_byes():
    ms = bk.build("single_elim", [10, 20, 30, 40, 50, 60])  # 6 teams in an 8 bracket
    bk.resolve(ms)
    byes = [m for m in ms if m["state"] == bk.BYE]
    assert sorted(m["winner"] for m in byes) == [10, 20]
    # The seeds that got byes are already in round 2
    r2 = [t for m in ms if m["key"][:2] == ("W", 2) for t in (m["team1"], m["team2"])]
    assert 10 in r2 and 20 in r2


def _play_out(fmt, n, seed):
    rnd = random.Random(seed)
    ms = bk.build(fmt, list(range(1, n + 1)))
    for _ in range(1000):
        champ = bk.resolve(ms)
        ready = [m for m in ms if m["state"] == bk.READY]
        if not ready:
            return ms, champ
        m = rnd.choice(ready)
        m["winner"] = rnd.choice([m["team1"], m["team2"]])
    raise AssertionError("bracket never finished")


ELIMS = [f for f in bk.FORMATS if f not in bk.ROUND_ROBINS]


@pytest.mark.parametrize("fmt", ELIMS)
def test_every_bracket_size_plays_out_to_one_champion(fmt):
    for n in range(bk.MIN_TEAMS[fmt], 33):
        for seed in range(3):
            ms, champ = _play_out(fmt, n, seed)
            assert champ in range(1, n + 1)
            losses = Counter()
            for m in ms:
                if m["state"] == bk.DONE:
                    losses[m["team2"] if m["winner"] == m["team1"] else m["team1"]] += 1
            out = 1 if fmt == "single_elim" else 2
            assert all(losses[t] == out for t in range(1, n + 1) if t != champ), (n, losses)
            assert losses[champ] < out
            nums = bk.number(ms)  # every played match has a number, byes have none
            played = {m["key"] for m in ms if m["state"] in (bk.DONE, bk.SKIPPED)}
            assert played <= set(nums) and not {m["key"] for m in ms if m["state"] == bk.BYE} & set(nums)
            assert sorted(nums.values()) == list(range(1, len(nums) + 1))


def test_double_elim_reset_final_only_when_losers_side_wins_grand_final():
    ms = bk.build("double_elim", [1, 2, 3, 4])
    by = {m["key"]: m for m in ms}
    gf, reset = by[("F", 1, 0)], by[("F", 2, 0)]
    # Seed 1 wins every winners-bracket match; seed 2 comes through the losers bracket.
    for key, w in [(("W", 1, 0), 1), (("W", 1, 1), 2), (("W", 2, 0), 1), (("L", 1, 0), 3), (("L", 2, 0), 2)]:
        bk.resolve(ms)
        by[key]["winner"] = w
    bk.resolve(ms)
    assert (gf["team1"], gf["team2"], gf["state"]) == (1, 2, bk.READY)
    gf["winner"] = 1
    assert bk.resolve(ms) == 1 and reset["state"] == bk.SKIPPED
    gf["winner"] = 2
    assert bk.resolve(ms) is None and reset["state"] == bk.READY
    reset["winner"] = 2
    assert bk.resolve(ms) == 2


def test_changed_result_drops_results_that_no_longer_fit():
    ms = bk.build("single_elim", [1, 2, 3, 4])
    by = {m["key"]: m for m in ms}
    bk.resolve(ms)
    by[("W", 1, 0)]["winner"] = 1
    by[("W", 1, 1)]["winner"] = 2
    bk.resolve(ms)
    by[("W", 2, 0)]["winner"] = 1
    by[("W", 1, 0)]["winner"] = 4  # correction: seed 4 actually won
    bk.resolve(ms)
    final = by[("W", 2, 0)]
    assert (final["team1"], final["state"], final["winner"], final["dropped"]) == (4, bk.READY, None, True)


def test_numbers_skip_byes_and_follow_playing_order():
    ms = bk.build("single_elim", [1, 2, 3, 4, 5])
    bk.resolve(ms)
    nums = bk.number(ms)
    assert sorted(nums.values()) == list(range(1, len(nums) + 1))
    assert len(nums) == 4  # 5 teams: 1 first-round match, 2 semis, 1 final
    assert nums[("W", 3, 0)] == 4


def test_round_names():
    assert bk.round_name("single_elim", "W", 1, 16) == "Round of 16"
    assert bk.round_name("single_elim", "W", 3, 16) == "Semifinals"
    assert bk.round_name("single_elim", "W", 4, 16) == "Final"
    assert bk.round_name("double_elim", "W", 3, 8) == "Winners final"
    assert bk.round_name("double_elim", "L", 4, 8) == "Losers final"
    assert bk.round_name("double_elim", "F", 2, 8) == "Reset final (if needed)"


# ---- database ----

@pytest.fixture()
def teams(db):
    """An event with a doubles division and `n` confirmed teams; returns (event, division, reg ids)."""
    def make(n, confirm=True):
        ev = db.add_event("Bracket Cup", "Feb 1", "Court A", 24, "GCash", "Club", "0917", "bank_transfer")
        db.add_division(ev, "Open Doubles", "doubles", 64, 0)
        div = db.list_divisions(ev)[0]["id"]
        ids = []
        for i in range(n):
            ref, err = db.register(ev, div, f"P{i}a", f"t{i}@x.com", f"0917{i:04d}", f"P{i}b")
            assert not err
            rid = db.get_by_ref(ref)["id"]
            if confirm:
                db.set_status(rid, "confirmed")
            ids.append(rid)
        return ev, div, ids
    return make


def test_bracket_uses_only_confirmed_teams(db, teams):
    ev, div, ids = teams(4)
    db.set_status(ids[3], "rejected")
    assert [t["id"] for t in db.confirmed_teams(div)] == ids[:3]
    _, err = db.create_bracket(div, "single_elim", ids)
    assert "confirmed" in err
    bid, err = db.create_bracket(div, "single_elim")
    assert err is None and bid
    b = db.get_bracket(div)
    assert set(b["teams"]) == set(ids[:3]) and b["size"] == 4
    assert "contact_email" not in str(b) and "t0@x.com" not in str(b)


def test_minimum_teams_and_one_bracket_per_division(db, teams):
    ev, div, ids = teams(2)
    assert "at least 3" in db.create_bracket(div, "double_elim")[1]
    assert db.create_bracket(div, "nope")[1]
    assert db.create_bracket(div, "single_elim")[1] is None
    assert "already has a bracket" in db.create_bracket(div, "single_elim")[1]
    assert db.bracket_formats(ev) == {div: "single_elim"}
    db.delete_bracket(div)
    assert db.get_bracket(div) is None and db.bracket_formats(ev) == {}


def test_record_results_through_to_champion(db, teams):
    ev, div, ids = teams(4)
    db.create_bracket(div, "single_elim", ids)
    def match(side, rnd, pos):
        return next(m for m in db.get_bracket(div)["matches"] if m["key"] == (side, rnd, pos))
    semi1, semi2 = match("W", 1, 0), match("W", 1, 1)
    assert (semi1["team1"], semi1["team2"]) == (ids[0], ids[3])
    assert db.record_result(div, match("W", 2, 0)["id"], 1) == "This match can't take a result yet."
    assert db.record_result(div, semi1["id"], 1, "11-7, 11-5") is None
    assert db.record_result(div, semi2["id"], 2) is None
    final = match("W", 2, 0)
    assert (final["team1"], final["team2"], final["state"]) == (ids[0], ids[2], "ready")
    assert match("W", 1, 0)["score"] == "11-7, 11-5"
    assert "other team" in db.record_result(div, final["id"], 2, "11-9")  # score says team 1 won
    assert db.record_result(div, final["id"], 2, "9-11") is None
    assert db.get_bracket(div)["champion"] == ids[2]
    # Score-only edit: the games decide, here the same winner
    assert db.record_result(div, final["id"], None, "9-11, 10-12") is None
    assert match("W", 2, 0)["winner"] == ids[2] and match("W", 2, 0)["games"] == [(9, 11), (10, 12)]
    # No score and no tap keeps the winner and drops the score
    assert db.record_result(div, final["id"], None) is None
    assert (match("W", 2, 0)["winner"], match("W", 2, 0)["score"]) == (ids[2], None)
    # Can't change a semi while the final has a result; clear the final first
    assert "later match" in db.record_result(div, semi1["id"], 2)
    assert "later match" in db.clear_result(div, semi1["id"])
    assert db.clear_result(div, final["id"]) is None
    assert db.record_result(div, semi1["id"], 2) is None
    final = match("W", 2, 0)
    assert (final["team1"], final["state"], final["score"]) == (ids[3], "ready", None)


def test_match_must_belong_to_the_division(db, teams):
    ev, div, ids = teams(2)
    _, div2, _ = teams(2)
    db.create_bracket(div, "single_elim")
    m = db.get_bracket(div)["matches"][0]
    assert db.record_result(div2, m["id"], 1) == "Match not found."


def test_double_elim_in_the_database(db, teams):
    ev, div, ids = teams(5)
    db.create_bracket(div, "double_elim", ids)
    rnd = random.Random(1)
    for _ in range(50):
        b = db.get_bracket(div)
        ready = [m for m in b["matches"] if m["state"] == "ready"]
        if not ready:
            break
        assert db.record_result(div, ready[0]["id"], rnd.choice([1, 2])) is None
    b = db.get_bracket(div)
    assert b["champion"] in ids
    nums = [m["num"] for m in b["matches"] if m["state"] != "bye"]
    assert sorted(nums) == list(range(1, len(nums) + 1))


# ---- pages ----

def test_admin_draws_bracket_and_records_result(client, db, teams):
    ev, div, ids = teams(3)
    assert client.get(f"/admin/d/{div}/bracket").status_code == 302  # login required
    login(client)
    html = client.get(f"/admin/d/{div}/bracket").get_data(as_text=True)
    assert "Draw the bracket" in html and "P0a &amp; P0b" in html
    # Seed the last team first
    r = post(client, f"/admin/d/{div}/bracket", {"format": "single_elim", f"seed_{ids[2]}": "1",
                                                 f"seed_{ids[0]}": "2", f"seed_{ids[1]}": "3"})
    assert r.status_code == 302
    b = db.get_bracket(div)
    first = next(m for m in b["matches"] if m["state"] == "ready")
    assert {first["team1"], first["team2"]} == {ids[0], ids[1]}
    bye = next(m for m in b["matches"] if m["state"] == "bye")
    assert bye["winner"] == ids[2]
    r = post(client, f"/admin/d/{div}/m/{first['id']}", {"action": "score", "g1_1": "11", "g1_2": "3"})
    assert r.status_code == 302
    html = client.get(f"/admin/d/{div}/bracket").get_data(as_text=True)
    assert 'name="g1_1" inputmode="numeric" pattern="[0-9]*" maxlength="2" value="11"' in html
    assert "Result saved." in html
    # Delete needs the confirm box
    post(client, f"/admin/d/{div}/bracket/delete")
    assert db.get_bracket(div)
    post(client, f"/admin/d/{div}/bracket/delete", {"confirm": "1"})
    assert db.get_bracket(div) is None


def test_admin_bracket_actions_need_login(client, db, teams):
    ev, div, ids = teams(2)
    db.create_bracket(div, "single_elim")
    m = db.get_bracket(div)["matches"][0]
    r = post(client, f"/admin/d/{div}/m/{m['id']}", {"winner": "1"})
    assert r.status_code == 302 and "/admin/login" in r.headers["Location"]
    assert db.get_bracket(div)["matches"][0]["state"] == "ready"
    post(client, f"/admin/d/{div}/bracket/delete", {"confirm": "1"})
    assert db.get_bracket(div)


def test_public_bracket_page_shows_names_not_contacts(client, db, teams):
    ev, div, ids = teams(4)
    assert client.get(f"/e/{ev}/bracket/{div}").status_code == 404
    assert "View bracket" not in client.get(f"/e/{ev}").get_data(as_text=True)
    db.create_bracket(div, "double_elim")
    assert "View bracket" in client.get(f"/e/{ev}").get_data(as_text=True)
    html = client.get(f"/e/{ev}/bracket/{div}").get_data(as_text=True)
    assert "Winners bracket" in html and "Losers bracket" in html and "Grand final" in html
    assert "P0a &amp; P0b" in html and "Loser of match 1" in html
    assert "@x.com" not in html and "0917000" not in html
    assert "Won?" not in html  # no result buttons on the public page
    # A division of another event gives 404
    ev2 = db.add_event("Other", "", "", 24, "x", "y", "z", "in_person")
    assert client.get(f"/e/{ev2}/bracket/{div}").status_code == 404


# ---- scores ----

@pytest.mark.parametrize("text,games", [
    ("11-7, 9-11, 11-5", [(11, 7), (9, 11), (11, 5)]),
    ("11–7 9:11", [(11, 7), (9, 11)]),
    ("15 to 13", [(15, 13)]),
    ("", []), (None, []), ([(11, "7")], [(11, 7)]),
])
def test_parse_score_accepts(text, games):
    assert bk.parse_score(text) == (games, None)


@pytest.mark.parametrize("bad", ["11-11", "abc", "11-7 then 3", "100-2", "-1-11", "11-7,11-8,11-9,11-1",
                                 [("x", 1)], [(None, 2)], [(11, 7)] * 4, "11-7; drop table",
                                 "١١-٧", [(11,)], [(True, 0)], [(11.5, 3)], [5]])
def test_parse_score_refuses(bad):
    games, err = bk.parse_score(bad)
    assert games is None and err


def test_score_decides_the_winner(db, teams):
    ev, div, ids = teams(2)
    db.create_bracket(div, "single_elim", ids)
    m = db.get_bracket(div)["matches"][0]
    assert "too long" in db.record_result(div, m["id"], None, "11-7, " * 20)
    assert db.record_result(div, m["id"], None, 117)
    assert "level" in db.record_result(div, m["id"], None, [(11, 7), (7, 11)])
    assert "Tap the team" in db.record_result(div, m["id"], None)
    assert db.record_result(div, m["id"], None, [(7, 11), (11, 9), (5, 11)]) is None
    b = db.get_bracket(div)
    assert b["champion"] == m["team2"] and b["matches"][0]["score"] == "7-11, 11-9, 5-11"


def test_admin_score_form_checks_each_game(client, db, teams):
    ev, div, ids = teams(2)
    db.create_bracket(div, "single_elim", ids)
    m = db.get_bracket(div)["matches"][0]
    login(client)
    for data in ({"g1_1": "11"}, {"g1_1": "11", "g1_2": "x"}, {"g1_1": "11", "g1_2": "150"},
                 {"g1_1": "11", "g1_2": "11"}, {"g2_1": "1", "g2_2": "-3"}):
        r = post(client, f"/admin/d/{div}/m/{m['id']}", dict(data, action="score"))
        assert r.status_code == 302
        assert db.get_bracket(div)["matches"][0]["state"] == "ready", data
    post(client, f"/admin/d/{div}/m/{m['id']}", {"action": "score", "g1_1": "4", "g1_2": "11",
                                                 "g3_1": "9", "g3_2": "11"})
    b = db.get_bracket(div)
    assert b["champion"] == m["team2"] and b["matches"][0]["games"] == [(4, 11), (9, 11)]
    html = client.get(f"/e/{ev}/bracket/{div}").get_data(as_text=True)
    assert ">11</span>" in html and ">4</span>" in html


# ---- round robin ----

@pytest.mark.parametrize("fmt", bk.ROUND_ROBINS)
@pytest.mark.parametrize("n", range(3, 17))
def test_round_robin_every_pair_meets_and_nobody_plays_twice_a_round(fmt, n):
    legs = 2 if fmt == "double_round_robin" else 1
    ms = bk.build(fmt, list(range(1, n + 1)))
    pairs = Counter(frozenset((m["team1"], m["team2"])) for m in ms)
    assert len(pairs) == n * (n - 1) // 2 and set(pairs.values()) == {legs}
    rounds = {}
    for m in ms:
        rounds.setdefault(m["round"], []).extend([m["team1"], m["team2"]])
    assert len(rounds) == legs * (n - 1 + n % 2)
    assert all(len(ts) == len(set(ts)) for ts in rounds.values())
    if legs == 2:  # the second meeting swaps who is listed first
        firsts = Counter((m["team1"], m["team2"]) for m in ms)
        assert set(firsts.values()) == {1}
    nums = bk.number(ms)
    assert sorted(nums.values()) == list(range(1, len(ms) + 1))
    bk.resolve(ms)
    assert all(m["state"] == bk.READY for m in ms)


def _rr(results, n=4):
    """A round robin over teams 1..n with results {(a, b): [(pa, pb), ...]} (a beat b if games say so)."""
    ms = bk.build("round_robin", list(range(1, n + 1)))
    for m in ms:
        a, b = m["team1"], m["team2"]
        if (a, b) in results:
            games = results[(a, b)]
        elif (b, a) in results:
            games = [(y, x) for x, y in results[(b, a)]]
        else:
            continue
        m["score"] = bk.format_score(games)
        m["winner"] = a if bk.score_winner(games) == 1 else b
    return ms


def test_round_robin_standings_and_tiebreakers():
    # 1 beats 2 and 3; 2 beats 3; 4 beats 1 big. 1, 2, 4 have 2 wins... set up a 3-way tie:
    ms = _rr({(1, 2): [(11, 9)], (2, 3): [(11, 9)], (3, 1): [(11, 9)],   # circle: h2h level
              (1, 4): [(11, 0)], (2, 4): [(11, 5)], (3, 4): [(11, 8)]})
    champ = bk.resolve(ms)
    table = bk.standings(ms)
    assert [r["won"] for r in table] == [2, 2, 2, 0]
    # Point difference: 1 = +2-2+11 = 11, 2 = -2+2+6 = 6, 3 = -2+2+3 = 3
    assert [r["team"] for r in table] == [1, 2, 3, 4] and champ == 1
    assert table[0]["points_for"] == 11 + 9 + 11 and table[0]["diff"] == 11
    assert table[3]["points_against"] == 33 and table[3]["games_lost"] == 3


def test_round_robin_head_to_head_beats_point_difference():
    ms = _rr({(1, 2): [(11, 9)], (2, 3): [(11, 0)], (3, 1): [(11, 9)],
              (1, 4): [(11, 9)], (2, 4): [(11, 0)], (4, 3): [(11, 0)]}, n=4)
    bk.resolve(ms)
    # 1, 2 have 2 wins each (3 and 4 have 1); 2 has the better difference but 1 beat 2.
    table = bk.standings(ms)
    assert [r["team"] for r in table[:2]] == [1, 2]


def test_round_robin_points_scored_then_seed():
    ms = _rr({(1, 2): [(11, 9)], (2, 3): [(11, 9)], (3, 1): [(11, 9)]}, n=3)
    bk.resolve(ms)
    t = bk.standings(ms)  # all 1-1, h2h level, diff 0, points 20 each: seed decides
    assert [r["team"] for r in t] == [1, 2, 3] and all(r["level"] for r in t)
    ms = _rr({(1, 2): [(11, 9)], (2, 3): [(13, 11)], (3, 1): [(11, 9)]}, n=3)
    bk.resolve(ms)
    t = bk.standings(ms)  # diff 0 each; 2 and 3 scored 22, 1 scored 20
    assert [r["team"] for r in t] == [2, 3, 1] and not t[2]["level"]
    assert bk.standings(ms, seeds=[3, 2, 1])[0]["team"] == 3


def test_round_robin_champion_only_when_every_match_is_played():
    ms = _rr({(1, 2): [(11, 9)], (2, 3): [(11, 9)]}, n=3)
    assert bk.resolve(ms) is None
    ms = _rr({(1, 2): [(11, 9)], (2, 3): [(11, 9)], (1, 3): [(11, 2)]}, n=3)
    assert bk.resolve(ms) == 1


@pytest.mark.parametrize("fmt", bk.ROUND_ROBINS)
def test_round_robin_in_the_database_and_pages(client, db, teams, fmt):
    ev, div, ids = teams(5)
    assert db.create_bracket(div, fmt, ids)[1] is None
    b = db.get_bracket(div)
    legs = 2 if fmt == "double_round_robin" else 1
    assert len(b["matches"]) == 10 * legs and b["standings"][0]["played"] == 0
    secs = bk.sections(b)
    assert len(secs) == legs and all(len(rest) == 1 for _, rounds in secs for _, _, rest in rounds)
    html = client.get(f"/e/{ev}/bracket/{div}").get_data(as_text=True)
    assert "Standings" in html and "sits out this round" in html and "0917" not in html
    rnd = random.Random(3)
    for m in b["matches"]:
        w = rnd.choice([1, 2])
        assert db.record_result(div, m["id"], None, [(11, 6)] if w == 1 else [(4, 11)]) is None
    b = db.get_bracket(div)
    assert b["champion"] == b["standings"][0]["team"] and b["to_play"] == 0
    assert sum(r["won"] for r in b["standings"]) == len(b["matches"])
    login(client)
    html = client.get(f"/admin/e/{ev}").get_data(as_text=True)
    assert "Finished</span>" in html
    # Results can be changed in any order: no later matches depend on them
    first = b["matches"][0]
    assert db.clear_result(div, first["id"]) is None
    assert db.get_bracket(div)["champion"] is None


def test_round_robin_team_limits(db, teams):
    ev, div, ids = teams(17)
    assert "at most 16" in db.create_bracket(div, "round_robin", ids)[1]
    assert db.create_bracket(div, "double_round_robin", ids[:3])[1] is None
    _, div2, ids2 = teams(2)
    assert "at least 3" in db.create_bracket(div2, "round_robin")[1]


def test_old_database_gets_new_columns(tmp_path, monkeypatch):
    """A pikol.db made before brackets.seeds existed gets the column on start-up."""
    import sqlalchemy as sa
    import db as dbmod
    url = f"sqlite:///{tmp_path / 'old.db'}"
    eng = sa.create_engine(url)
    with eng.begin() as c:
        c.execute(sa.text("CREATE TABLE brackets (id INTEGER PRIMARY KEY, division_id INTEGER NOT NULL UNIQUE, "
                          "format VARCHAR(20) NOT NULL, size INTEGER NOT NULL, created_at DATETIME)"))
        c.execute(sa.text("INSERT INTO brackets (division_id, format, size) VALUES (1, 'single_elim', 2)"))
    monkeypatch.setenv("DATABASE_URL", url)
    dbmod._engine = None
    try:
        cols = {c["name"] for c in sa.inspect(dbmod.engine()).get_columns("brackets")}
        assert "seeds" in cols
        with dbmod.engine().connect() as c:
            assert c.execute(sa.text("SELECT seeds FROM brackets")).scalar() is None
    finally:
        dbmod._engine = None


def test_long_score_inputs_are_refused_not_cut(client, db, teams):
    ev, div, ids = teams(2)
    db.create_bracket(div, "single_elim", ids)
    m = db.get_bracket(div)["matches"][0]
    login(client)
    post(client, f"/admin/d/{div}/m/{m['id']}", {"action": "score", "g1_1": "1100", "g1_2": "5"})
    assert db.get_bracket(div)["matches"][0]["state"] == "ready"


def test_status_change_warns_when_team_is_in_a_bracket(client, db, teams):
    ev, div, ids = teams(3)
    db.create_bracket(div, "round_robin", ids)
    assert db.in_bracket(ids[0]) and not db.in_bracket(10**6)
    login(client)
    post(client, f"/admin/reg/{ids[0]}", {"action": "cancelled", "event_id": str(ev)})
    html = client.get(f"/admin/e/{ev}").get_data(as_text=True)
    assert "still in its division&#39;s bracket" in html or "still in its division's bracket" in html


def test_old_winner_first_scores_are_read_the_right_way_round(db, teams):
    ev, div, ids = teams(2)
    db.create_bracket(div, "single_elim", ids)
    m = db.get_bracket(div)["matches"][0]
    assert db.record_result(div, m["id"], 2) is None
    with db.engine().begin() as c:  # an old free-text score, written winner first
        c.execute(db.update(db.matches).where(db.matches.c.id == m["id"]).values(score="11-7, 11-8"))
    m2 = db.get_bracket(div)["matches"][0]
    assert m2["games"] == [(7, 11), (8, 11)]
    with db.engine().begin() as c:  # a score that fits neither way counts nothing
        c.execute(db.update(db.matches).where(db.matches.c.id == m["id"]).values(score="11-7, 7-11"))
    assert db.get_bracket(div)["matches"][0]["games"] == []


def test_tapping_the_other_team_with_the_old_score_fixes_the_result(client, db, teams):
    ev, div, ids = teams(2)
    db.create_bracket(div, "single_elim", ids)
    m = db.get_bracket(div)["matches"][0]
    login(client)
    form = {"g1_1": "11", "g1_2": "7", "g2_1": "11", "g2_2": "9"}
    post(client, f"/admin/d/{div}/m/{m['id']}", dict(form, action="score"))
    assert db.get_bracket(div)["champion"] == m["team1"]
    post(client, f"/admin/d/{div}/m/{m['id']}", dict(form, winner="2"))  # same old score, tap team 2
    b = db.get_bracket(div)
    assert b["champion"] == m["team2"] and b["matches"][0]["score"] is None
    # A new score that disagrees with the tap is still refused
    post(client, f"/admin/d/{div}/m/{m['id']}", {"g1_1": "11", "g1_2": "2", "winner": "2"})
    assert db.get_bracket(div)["matches"][0]["score"] is None


# ---- "By round" / "Full bracket" layouts ----

def _start_round(html):
    import re
    return [int(x) for x in re.findall(r'data-car data-start="(\d+)"', html)]


def test_tab_labels_are_short():
    assert bk.tab_label("Quarterfinals") == "Quarters"
    assert bk.tab_label("Semifinals") == "Semis"
    assert bk.tab_label("Round of 16") == "R16"
    assert bk.tab_label("Losers round 3") == "L3"
    assert bk.tab_label("Reset final (if needed)") == "Reset final"
    assert bk.tab_label("Final") == "Final" and bk.tab_label("Round 2") == "Round 2"


def test_bracket_page_has_view_switch_and_round_tabs(client, db, teams):
    ev, div, ids = teams(8)
    db.create_bracket(div, "single_elim")
    html = client.get(f"/e/{ev}/bracket/{div}").get_data(as_text=True)
    assert 'data-bv-set="rounds"' in html and "By round" in html
    assert 'data-bv-set="full"' in html and "Full bracket" in html
    assert ">Quarters<" in html and ">Semis<" in html and ">Final<" in html
    assert "Round 1 of 3" in html and _start_round(html) == [0]
    # Each match card is drawn once: both layouts share the same markup.
    import re
    assert len(re.findall(r'id="m\d+"', html)) == len(db.get_bracket(div)["matches"])
    # static/theme.js, loaded in the <head> without defer, picks the layout before the page paints.
    head = html.split("</head>")[0]
    assert '/static/theme.js"></script>' in head
    js = client.get("/static/theme.js").get_data(as_text=True)
    assert "bracketView" in js and "data-bv" in js


def test_by_round_opens_on_the_round_being_played(client, db, teams):
    ev, div, ids = teams(4)
    db.create_bracket(div, "single_elim")
    b = db.get_bracket(div)
    for m in [m for m in b["matches"] if m["round"] == 1]:
        assert db.record_result(div, m["id"], 1) is None
    html = client.get(f"/e/{ev}/bracket/{div}").get_data(as_text=True)
    assert _start_round(html) == [1]
    final = [m for m in db.get_bracket(div)["matches"] if m["round"] == 2][0]
    assert db.record_result(div, final["id"], 1) is None
    html = client.get(f"/e/{ev}/bracket/{div}").get_data(as_text=True)
    assert _start_round(html) == [1]  # finished: the last round, with the final result


def test_round_robin_has_short_and_full_standings(client, db, teams):
    ev, div, ids = teams(4)
    db.create_bracket(div, "round_robin")
    html = client.get(f"/e/{ev}/bracket/{div}").get_data(as_text=True)
    assert html.count("<h2 class=\"text-lg font-bold\">Standings</h2>") == 2
    assert "W-L" in html and "Tap a team for its points" in html
    assert 'href="#up-next"' in html and 'id="up-next"' in html
    assert html.count("data-rr-round") == 3
    assert "@x.com" not in html and "0917" not in html


def test_admin_bracket_page_has_view_switch(client, db, teams):
    ev, div, ids = teams(4)
    db.create_bracket(div, "double_elim")
    login(client)
    html = client.get(f"/admin/d/{div}/bracket").get_data(as_text=True)
    assert "Full bracket" in html and "By round" in html and "bv-wide" in html
    assert len(_start_round(html)) == 3  # winners, losers and finals each get tabs
