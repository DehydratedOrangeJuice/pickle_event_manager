import random
from collections import Counter

import pytest

import brackets as bk
from test_app import login, post  # noqa: F401  (fixtures app/client come from test_app)
from test_app import app, client  # noqa: F401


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


@pytest.mark.parametrize("fmt", list(bk.FORMATS))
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
    assert db.record_result(div, final["id"], 2, "11-9") is None
    assert db.get_bracket(div)["champion"] == ids[2]
    # Score-only edit keeps the winner
    assert db.record_result(div, final["id"], None, "11-9, 12-10") is None
    assert match("W", 2, 0)["winner"] == ids[2]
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
    r = post(client, f"/admin/d/{div}/m/{first['id']}", {"winner": "1", "score": "11-3"})
    assert r.status_code == 302
    html = client.get(f"/admin/d/{div}/bracket").get_data(as_text=True)
    assert "11-3" in html and "Result saved." in html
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
