"""League rules (league.py): schedule, game scores, tie points, standings, playoffs."""
from collections import Counter

import pytest

import league as lg


# ---------------------------------------------------------------- schedule

def test_schedule_is_a_double_round_robin():
    ties = lg.regular_schedule()
    assert len(ties) == 7 * 2 * 4
    pairs = Counter(frozenset((t["a"], t["b"])) for t in ties)
    assert len(pairs) == 28 and set(pairs.values()) == {2}


def test_every_team_plays_once_per_round_and_never_the_same_opponent_twice_a_night():
    ties = lg.regular_schedule()
    for week in range(1, 8):
        night = [t for t in ties if t["week"] == week]
        for rnd in (1, 2):
            teams = [x for t in night if t["round"] == rnd for x in (t["a"], t["b"])]
            assert sorted(teams) == list(range(1, 9))
            assert sorted(t["court"] for t in night if t["round"] == rnd) == [1, 2, 3, 4]
        pairs = [frozenset((t["a"], t["b"])) for t in night]
        assert len(set(pairs)) == 8


def test_courts_rotate_so_team_8_is_not_always_on_court_1():
    courts = {t["court"] for t in lg.regular_schedule() if 8 in (t["a"], t["b"])}
    assert len(courts) == 4


# ---------------------------------------------------------------- games

@pytest.mark.parametrize("a,b", [(11, 0), (11, 9), (12, 10), (13, 11), (13, 12), (9, 7),
                                 (8, 8), (12, 12), (11, 10), (0, 0), (10, 12)])
def test_valid_game_scores(a, b):
    assert lg.check_game(a, b) is None


@pytest.mark.parametrize("a,b", [(14, 12), (13, 10), (12, 9), (13, 13), (-1, 3), (99, 0),
                                 ("11", 3), (True, 3), (11.0, 2)])
def test_impossible_game_scores(a, b):
    assert lg.check_game(a, b)


def test_finished_and_winner():
    assert lg.game_finished(11, 9) and lg.game_finished(13, 12)
    assert not lg.game_finished(11, 10) and not lg.game_finished(9, 7)
    assert lg.game_winner(9, 7) == "a" and lg.game_winner(8, 8) is None


# ---------------------------------------------------------------- ties

def test_three_games_win_the_bonus():
    s = lg.tie_summary([(11, 5), (11, 7), (11, 9), (3, 11)])
    assert (s["lp_a"], s["lp_b"]) == (4, 1) and s["winner"] == "a"


def test_four_nil_gives_five_points():
    s = lg.tie_summary([(11, 0)] * 4)
    assert (s["lp_a"], s["lp_b"]) == (5, 0)


def test_two_two_split_goes_to_total_points():
    # the league doc's example: A 38, B 36 -> A 3, B 2
    s = lg.tie_summary([(11, 9), (11, 7), (8, 11), (8, 9)])
    assert (s["pts_a"], s["pts_b"]) == (38, 36)
    assert (s["lp_a"], s["lp_b"]) == (3, 2) and s["winner"] == "a"


def test_two_two_split_with_level_totals_gives_no_bonus():
    s = lg.tie_summary([(11, 9), (11, 9), (9, 11), (9, 11)])
    assert (s["lp_a"], s["lp_b"]) == (2, 2) and s["winner"] is None


def test_level_unfinished_game_counts_for_nobody():
    s = lg.tie_summary([(11, 5), (11, 7), (5, 11), (8, 8)])
    assert (s["won_a"], s["won_b"]) == (2, 1)
    assert s["winner"] == "a" and (s["lp_a"], s["lp_b"]) == (3, 1)


def test_incomplete_tie_has_no_bonus_yet():
    s = lg.tie_summary([(11, 5), (11, 7), (11, 3), None])
    assert not s["complete"] and s["lp_a"] == 3 and s["winner"] is None


def test_capped_differential():
    s = lg.tie_summary([(11, 2), (9, 11), (11, 0), (11, 9)])
    assert s["diff_a"] == 7 - 2 + 7 + 2 and s["diff_b"] == -s["diff_a"]


def test_tie_winner_uses_decider_only_when_level():
    tie = {"a": 10, "b": 20, "games": [(11, 9), (11, 9), (9, 11), (9, 11)], "decider": 20}
    assert lg.tie_winner(tie) == 20 and lg.tie_loser(tie) == 10
    tie["decider"] = 99
    assert lg.tie_winner(tie) is None
    tie["games"][0] = (11, 8)
    assert lg.tie_winner(tie) == 10


# ---------------------------------------------------------------- standings

def _tie(a, b, *games, stage="regular"):
    return {"a": a, "b": b, "games": list(games), "stage": stage}


WIN = [(11, 5)] * 3 + [(5, 11)]     # a 4 points, b 1
SPLIT_A = [(11, 9), (11, 9), (9, 11), (9, 10)]  # 2-2, A more points -> A 3, B 2


def test_standings_by_league_points_and_counts():
    rows = lg.standings([1, 2, 3], [_tie(1, 2, *WIN), _tie(2, 3, *WIN), _tie(1, 3, *WIN)])
    assert [r["team"] for r in rows] == [1, 2, 3]
    top = rows[0]
    assert (top["points"], top["won"], top["games_won"], top["played"]) == (8, 2, 6, 2)
    assert rows[2]["points"] == 2


def test_incomplete_and_playoff_ties_do_not_count():
    rows = lg.standings([1, 2], [_tie(1, 2, (11, 0)), _tie(2, 1, *WIN, stage="final")])
    assert all(r["points"] == 0 and r["played"] == 0 for r in rows)


def test_deductions_lower_points():
    rows = lg.standings([1, 2], [_tie(1, 2, *SPLIT_A)], deductions={1: 2})
    assert [(r["team"], r["points"]) for r in rows] == [(2, 2), (1, 1)]
    assert rows[1]["deducted"] == 2


def test_head_to_head_breaks_two_way_tie():
    # 1 v 2: 1 earns 4 + 2 = 6, 2 earns 1 + 3 = 4. Outside: 1 gets 3, 2 gets 5. Both on 9.
    ties = [_tie(1, 2, *WIN), _tie(2, 1, *SPLIT_A),
            _tie(1, 3, *SPLIT_A), _tie(2, 3, *[(11, 0)] * 4)]
    rows = lg.standings([1, 2, 3], ties)
    p = {r["team"]: r["points"] for r in rows}
    assert p[1] == p[2] == 9
    assert [r["team"] for r in rows][:2] == [1, 2]
    assert rows[0]["tiebreak"] == lg.TIEBREAKERS[1]


def test_point_differential_breaks_tie_when_head_to_head_is_level():
    big = [(11, 0)] * 3 + [(0, 11)]     # diff capped +7+7+7-7 = 14
    small = [(11, 9)] * 3 + [(9, 11)]   # +2+2+2-2 = 4
    ties = [_tie(1, 3, *big), _tie(2, 4, *small)]
    rows = lg.standings([1, 2, 3, 4], ties)
    assert [r["team"] for r in rows][:2] == [1, 2]
    assert rows[0]["diff"] == 14 and rows[1]["diff"] == 4
    assert rows[0]["tiebreak"] == lg.TIEBREAKERS[2]


def test_margin_cap_means_points_scored_decides():
    # both teams +28 capped; team 2 scored more points overall
    ties = [_tie(1, 3, *[(11, 0)] * 4), _tie(2, 4, *[(13, 6)] * 4)]
    rows = lg.standings([1, 2, 3, 4], ties)
    assert [r["team"] for r in rows][:2] == [2, 1]
    assert rows[0]["tiebreak"] == lg.TIEBREAKERS[3]


def test_fewest_allowed_then_decider_then_team_number():
    ties = [_tie(1, 3, *[(11, 4)] * 4), _tie(2, 4, *[(11, 4)] * 4)]
    rows = lg.standings([1, 2, 3, 4], ties)
    assert [r["team"] for r in rows][:2] == [1, 2]
    assert rows[0]["tiebreak"] is None
    assert lg.needs_decider(rows) == [[1, 2], [3, 4]]
    rows = lg.standings([1, 2, 3, 4], ties, decider_order=[2, 1])
    assert [r["team"] for r in rows][:2] == [2, 1]
    assert rows[0]["tiebreak"] == lg.TIEBREAKERS[5]
    assert lg.needs_decider(rows) == [[3, 4]]


def test_three_way_head_to_head_reapplies_inside_subgroup():
    # 1, 2, 3 all level on points. Among the three: 1 has most h2h; 2 and 3 level among
    # the three, but 2 beat 3 when only their meeting counts? With one tie each that is the
    # same thing, so check instead that h2h among only the tied teams is used.
    ties = [_tie(1, 2, *WIN), _tie(2, 3, *WIN), _tie(3, 1, *WIN),
            _tie(1, 4, *SPLIT_A)]  # 1 gets 3 extra outside the group
    ties.append(_tie(5, 2, *[(5, 11)] * 4))  # 2 gets 5 extra outside
    ties.append(_tie(3, 6, *[(11, 0)] * 4))   # 3 gets 5 extra
    rows = lg.standings([1, 2, 3, 4, 5, 6], ties)
    pts = {r["team"]: r["points"] for r in rows}
    assert pts[2] == pts[3] == 10 and pts[1] == 8
    # 2 v 3 head to head: 2 won 4-1
    assert [r["team"] for r in rows][:2] == [2, 3]


# ---------------------------------------------------------------- playoffs

def test_playoff_rounds():
    seeded = [11, 12, 13, 14, 15, 16, 17, 18]
    r1 = lg.playoff_round1(seeded)
    assert [(t["stage"], t["a"], t["b"]) for t in r1] == [
        ("semi", 11, 14), ("semi", 12, 13), ("consolation", 15, 18), ("consolation", 16, 17)]
    assert [t["a"] for t in lg.playoff_round2(r1)] == [None] * 4
    for t in r1:
        t["games"] = WIN
    r2 = lg.playoff_round2(r1)
    assert [(t["stage"], t["a"], t["b"]) for t in r2] == [
        ("final", 11, 12), ("third", 14, 13), ("fifth", 15, 16), ("seventh", 18, 17)]
    for t in r2:
        t["games"] = [(5, 11)] * 4
    assert lg.final_places(r2) == {1: 12, 2: 11, 3: 13, 4: 14, 5: 16, 6: 15, 7: 17, 8: 18}


def test_playoffs_need_eight_teams():
    with pytest.raises(ValueError):
        lg.playoff_round1([1, 2, 3])
