"""League play rules, with no database code (db.py stores what this works out).

The Pikol League format: 8 teams, 8 weeks. Weeks 1 to 7 are a double round robin, two
rounds a night, four ties per round on four courts. Week 8 is the playoffs.

A *tie* is one team-vs-team match of four games, played in this order: Women's Doubles,
Men's Doubles, Mixed Doubles A, Mixed Doubles B. Games go to 11, win by 2, hard cap 13.
A game stopped by the time window is kept as-is (for example 9-7, won by the higher score;
a level unfinished game is won by nobody).

Tie points: 1 league point per game won, plus 1 bonus point for winning the tie (3 or 4 of
the 4 games). When neither team wins 3 games, the bonus goes to the team with more points
scored across the 4 games; level totals give no bonus. A tie counts in the standings only
once all four games have a score.

Standings: league points (minus deductions), then for teams still level: head-to-head league
points in the ties among the tied teams only, point differential with each game's margin
capped at 7, points scored, fewest points allowed, and finally a deciding game the organizer
records (otherwise team number).
"""

GAMES = ("WD", "MD", "XA", "XB")
GAME_NAMES = {"WD": "Women's Doubles", "MD": "Men's Doubles",
              "XA": "Mixed Doubles A", "XB": "Mixed Doubles B"}
TEAMS = 8
REGULAR_WEEKS = 7
PLAYOFF_WEEK = 8
COURTS = 4
GAME_TO = 11
WIN_BY = 2
CAP = 13
MARGIN_CAP = 7
TIEBREAKERS = ("League points", "Head-to-head league points among the tied teams",
               "Point differential (each game's margin capped at 7)", "Points scored",
               "Fewest points allowed", "Deciding game")

# The matchday table from the league document: 7 matchdays, each a set of 4 pairings that
# uses all 8 teams once. Together they pair every team with every other team exactly once.
MATCHDAYS = (
    ((1, 8), (2, 7), (3, 6), (4, 5)),
    ((2, 8), (1, 3), (4, 7), (5, 6)),
    ((3, 8), (1, 5), (2, 4), (6, 7)),
    ((4, 8), (1, 7), (2, 6), (3, 5)),
    ((5, 8), (1, 2), (3, 7), (4, 6)),
    ((6, 8), (1, 4), (2, 3), (5, 7)),
    ((7, 8), (1, 6), (2, 5), (3, 4)),
)
# Week -> (round 1 matchday, round 2 matchday). Every matchday is played twice over the
# season and never twice in one night, so no team meets the same opponent twice a night.
WEEK_PLAN = ((1, 4), (2, 5), (3, 6), (4, 7), (5, 1), (6, 2), (7, 3))

# Playoff stages. Round 1: semifinals 1v4 and 2v3, consolation 5v8 and 6v7.
# Round 2: final and 3rd place from the semifinals, 5th and 7th place from the consolation.
STAGES = {"regular": "Regular season", "semi": "Semifinal", "consolation": "Consolation",
          "final": "Championship", "third": "3rd place", "fifth": "5th place",
          "seventh": "7th place"}
PLAYOFF_ROUND1 = (("semi", 1, 4), ("semi", 2, 3), ("consolation", 5, 8), ("consolation", 6, 7))
# (stage, takes the winners or losers, of round 1 ties at these positions)
PLAYOFF_ROUND2 = (("final", "W", 0, 1), ("third", "L", 0, 1),
                  ("fifth", "W", 2, 3), ("seventh", "L", 2, 3))


# ---------------------------------------------------------------- schedule

def regular_schedule():
    """The regular season as a list of ties: dicts with week, round, court and the team
    numbers a and b. Courts rotate one step each week so no team keeps the same court."""
    ties = []
    for week, matchdays in enumerate(WEEK_PLAN, start=1):
        for rnd, md in enumerate(matchdays, start=1):
            for i, (a, b) in enumerate(MATCHDAYS[md - 1]):
                court = (i + week - 1) % COURTS + 1
                ties.append({"week": week, "round": rnd, "court": court, "a": a, "b": b,
                             "stage": "regular"})
    ties.sort(key=lambda t: (t["week"], t["round"], t["court"]))
    return ties


# ---------------------------------------------------------------- games

def check_game(a, b):
    """None if (a, b) is a score a game can end on or be stopped at, else the reason.

    Allowed: 0 to 13 each. Above 11 the scores must be within 2 (the game ends as soon as
    someone has 11+ and leads by 2), and 13-13 can't happen (13 ends the game)."""
    if not all(isinstance(x, int) and not isinstance(x, bool) for x in (a, b)):
        return "Scores must be whole numbers."
    if min(a, b) < 0 or max(a, b) > CAP:
        return f"Scores go from 0 to {CAP}."
    hi, lo = max(a, b), min(a, b)
    if hi > GAME_TO and lo < hi - WIN_BY:
        return f"{hi}-{lo} can't happen: the game ends at {GAME_TO}+ with a {WIN_BY} point lead."
    if lo == CAP:
        return f"{CAP}-{CAP} can't happen: the game ends at {CAP}."
    return None


def game_winner(a, b):
    """'a', 'b' or None (level). A stopped game goes to the higher score."""
    if a > b:
        return "a"
    if b > a:
        return "b"
    return None


def game_finished(a, b):
    hi, lo = max(a, b), min(a, b)
    return hi == CAP or (hi >= GAME_TO and hi - lo >= WIN_BY)


def capped(margin):
    return max(-MARGIN_CAP, min(MARGIN_CAP, margin))


# ---------------------------------------------------------------- ties

def tie_summary(games):
    """Work out one tie from its games: a list of (a, b) score pairs or None, in GAMES order.

    Returns games won, points scored, capped differential, bonus and league points for each
    side, plus `complete` (all four games scored) and `winner` ('a', 'b' or None). The bonus
    and the winner are only given once the tie is complete."""
    games = list(games) + [None] * (len(GAMES) - len(games))
    s = {"won_a": 0, "won_b": 0, "pts_a": 0, "pts_b": 0, "diff_a": 0, "played": 0,
         "bonus_a": 0, "bonus_b": 0, "winner": None}
    for g in games[:len(GAMES)]:
        if g is None:
            continue
        a, b = g
        s["played"] += 1
        s["pts_a"] += a
        s["pts_b"] += b
        s["diff_a"] += capped(a - b)
        w = game_winner(a, b)
        if w:
            s["won_" + w] += 1
    s["complete"] = s["played"] == len(GAMES)
    if s["complete"]:
        if s["won_a"] >= 3:
            s["winner"] = "a"
        elif s["won_b"] >= 3:
            s["winner"] = "b"
        elif s["pts_a"] != s["pts_b"]:
            s["winner"] = "a" if s["pts_a"] > s["pts_b"] else "b"
        if s["winner"]:
            s["bonus_" + s["winner"]] = 1
    s["diff_b"] = -s["diff_a"]
    s["lp_a"] = s["won_a"] + s["bonus_a"]
    s["lp_b"] = s["won_b"] + s["bonus_b"]
    return s


def tie_winner(tie):
    """Team id that wins a tie: 3+ games, else more total points, else the recorded deciding
    game (tie['decider']). None while unfinished or undecided."""
    s = tie_summary(tie.get("games") or [])
    if not s["complete"]:
        return None
    if s["winner"]:
        return tie[s["winner"]]
    d = tie.get("decider")
    return d if d in (tie["a"], tie["b"]) else None


def tie_loser(tie):
    w = tie_winner(tie)
    if w is None:
        return None
    return tie["b"] if w == tie["a"] else tie["a"]


# ---------------------------------------------------------------- standings

def _blank(team):
    return {"team": team, "played": 0, "won": 0, "lost": 0, "drawn": 0, "games_won": 0,
            "games_lost": 0, "pf": 0, "pa": 0, "diff": 0, "lp": 0, "deducted": 0,
            "points": 0}


def standings(teams, ties, deductions=None, decider_order=None):
    """Ranked rows, one per team.

    teams: team ids in team-number order (the last fallback).
    ties: dicts with a, b (team ids), stage and games; only complete regular-season ties count.
    deductions: {team id: points taken off} (positive numbers).
    decider_order: team ids in the order the organizer's deciding games put them; used only
    when every other tiebreaker is level.
    Each row gets `rank` (1-based) and `tiebreak`: the name of the tiebreaker that placed it
    above the next team, or None when league points alone did."""
    rows = {t: _blank(t) for t in teams}
    done = [t for t in ties if t.get("stage", "regular") == "regular"
            and t["a"] in rows and t["b"] in rows]
    sums = []
    for t in done:
        s = tie_summary(t["games"])
        if not s["complete"]:
            continue
        sums.append((t, s))
        for side, other in (("a", "b"), ("b", "a")):
            r = rows[t[side]]
            r["played"] += 1
            r["games_won"] += s["won_" + side]
            r["games_lost"] += s["won_" + other]
            r["pf"] += s["pts_" + side]
            r["pa"] += s["pts_" + other]
            r["diff"] += s["diff_" + side]
            r["lp"] += s["lp_" + side]
            if s["winner"] == side:
                r["won"] += 1
            elif s["winner"] == other:
                r["lost"] += 1
            else:
                r["drawn"] += 1
    for team, pts in (deductions or {}).items():
        if team in rows:
            rows[team]["deducted"] += pts
    for r in rows.values():
        r["points"] = r["lp"] - r["deducted"]

    order = {t: i for i, t in enumerate(teams)}
    decided = {t: i for i, t in enumerate(decider_order or [])}

    def h2h(group):
        g = set(group)
        pts = {t: 0 for t in group}
        for t, s in sums:
            if t["a"] in g and t["b"] in g:
                pts[t["a"]] += s["lp_a"]
                pts[t["b"]] += s["lp_b"]
        return pts

    reasons = {}

    def rank(group):
        """Order a group of teams level on league points."""
        if len(group) == 1:
            return group
        hp = h2h(group)
        values = sorted({hp[t] for t in group}, reverse=True)
        if len(values) > 1:
            out = []
            for v in values:
                sub = [t for t in group if hp[t] == v]
                out += rank(sub)
            # every team above a different-h2h neighbour was placed by head-to-head
            for i in range(len(out) - 1):
                if hp[out[i]] != hp[out[i + 1]]:
                    reasons[out[i]] = TIEBREAKERS[1]
            return out
        later = [("diff", 2, 1), ("pf", 3, 1), ("pa", 4, -1)]

        def key(t):
            r = rows[t]
            return tuple(-r[f] * sign for f, _, sign in later) + (decided.get(t, len(decided)),
                                                                   order[t])
        out = sorted(group, key=key)
        for i in range(len(out) - 1):
            ka, kb = key(out[i]), key(out[i + 1])
            for j, (_, idx, _) in enumerate(later):
                if ka[j] != kb[j]:
                    reasons[out[i]] = TIEBREAKERS[idx]
                    break
            else:
                reasons[out[i]] = TIEBREAKERS[5] if ka[3] != kb[3] else None
        return out

    by_points = {}
    for t in teams:
        by_points.setdefault(rows[t]["points"], []).append(t)
    ranked = []
    for pts in sorted(by_points, reverse=True):
        ranked += rank(by_points[pts])
    result = []
    for i, t in enumerate(ranked, start=1):
        r = rows[t]
        r["rank"] = i
        r["tiebreak"] = reasons.get(t) if (i < len(ranked) and
                                            rows[ranked[i]]["points"] == r["points"]) else None
        result.append(r)
    return result


def needs_decider(rows):
    """Groups of team ids (from `standings`) level on every tiebreaker, with no deciding game
    recorded between them yet."""
    groups, cur = [], [rows[0]["team"]] if rows else []
    for up, down in zip(rows, rows[1:]):
        if up["points"] == down["points"] and up["tiebreak"] is None:
            cur.append(down["team"])
        else:
            if len(cur) > 1:
                groups.append(cur)
            cur = [down["team"]]
    if len(cur) > 1:
        groups.append(cur)
    return groups


# ---------------------------------------------------------------- playoffs

def playoff_round1(seeded):
    """Week 8 round 1 from the team ids in standings order: semifinals 1v4 and 2v3,
    consolation 5v8 and 6v7, on courts 1 to 4."""
    if len(seeded) != TEAMS:
        raise ValueError(f"Playoffs need {TEAMS} teams.")
    return [{"week": PLAYOFF_WEEK, "round": 1, "court": c, "stage": stage,
             "a": seeded[x - 1], "b": seeded[y - 1]}
            for c, (stage, x, y) in enumerate(PLAYOFF_ROUND1, start=1)]


def playoff_round2(round1):
    """Week 8 round 2 from the four round 1 ties (in court order). A slot is None until the
    tie that feeds it has a winner."""
    out = []
    for c, (stage, kind, i, j) in enumerate(PLAYOFF_ROUND2, start=1):
        pick = tie_winner if kind == "W" else tie_loser
        out.append({"week": PLAYOFF_WEEK, "round": 2, "court": c, "stage": stage,
                    "a": pick(round1[i]), "b": pick(round1[j])})
    return out


def final_places(round2):
    """{place: team id} for places 1 to 8 once the round 2 ties are decided (missing
    places are left out)."""
    places = {}
    for tie, (first, second) in zip(round2, ((1, 2), (3, 4), (5, 6), (7, 8))):
        w, l = tie_winner(tie), tie_loser(tie)
        if w is not None:
            places[first], places[second] = w, l
    return places
