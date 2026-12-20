"""Bracket shapes and results, with no database code (db.py stores what this builds).

A bracket is a list of matches. Each match has two slots. A slot is either filled at the
draw (a seeded team, or None for a bye) or fed by an earlier match: its winner ("W") or
its loser ("L"). `resolve` works out every slot from the draw plus the recorded winners,
so a corrected result flows through the whole bracket on its own.

Formats:
- round_robin: every team plays every other team once; standings decide the winner.
- double_round_robin: the same, twice (second leg with the sides swapped).
- single_elim: lose once and you're out.
- double_elim: lose once and you drop to the losers bracket; lose twice and you're out.
  The losers-bracket champion meets the winners-bracket champion in the grand final. If the
  losers-bracket team wins it, both teams have one loss, so a reset final decides it.

Scores: a match can carry a score, one (team1 points, team2 points) pair per game, stored as
text like "11-7, 9-11, 11-5" (team1 first). The games won decide the winner when a score is
given. Points feed the round robin tiebreakers and are shown for every format.
"""
import re

FORMATS = {"single_elim": "Single elimination", "double_elim": "Double elimination",
           "round_robin": "Round robin", "double_round_robin": "Double round robin"}
ROUND_ROBINS = ("round_robin", "double_round_robin")
MIN_TEAMS = {"single_elim": 2, "double_elim": 3, "round_robin": 3, "double_round_robin": 3}
MAX_TEAMS = 128
MAX_TEAMS_BY_FORMAT = {"single_elim": MAX_TEAMS, "double_elim": MAX_TEAMS,
                       "round_robin": 16, "double_round_robin": 16}  # 16 teams = 120 / 240 matches
MAX_GAMES = 3      # games per match (best of three)
MAX_POINTS = 99    # points per game, a sanity bound
TIEBREAKERS = ("Wins", "Head-to-head wins among the tied teams", "Point difference",
               "Points scored", "Seed")

# Match states, worked out by resolve()
WAITING = "waiting"   # a slot still depends on a match that hasn't been played
READY = "ready"       # both teams known, no result yet
DONE = "done"         # result recorded
BYE = "bye"           # only one team (or none) reaches it: they go through without playing
SKIPPED = "skipped"   # reset final not needed: the winners-bracket team won the grand final


def bracket_size(n):
    """Smallest power of two that fits n teams."""
    size = 2
    while size < n:
        size *= 2
    return size


def seed_order(size):
    """Seed number at each first-round position, so seed 1 and 2 can only meet in the final.
    seed_order(8) == [1, 8, 4, 5, 2, 7, 3, 6]."""
    order = [1, 2]
    while len(order) < size:
        n = len(order) * 2
        order = [s for x in order for s in (x, n + 1 - x)]
    return order


def build(fmt, team_ids):
    """The matches for `team_ids` (best seed first). Each match is a dict with
    key (side, round, pos), side W (winners/main), L (losers) or F (grand final),
    and src1/src2: None for a draw slot, else (key of the feeding match, "W" or "L").
    Draw slots carry team1/team2 (None = bye). Matches come out in an order where every
    match appears after the matches that feed it."""
    if fmt not in FORMATS:
        raise ValueError(f"format must be one of {tuple(FORMATS)}")
    if not MIN_TEAMS[fmt] <= len(team_ids) <= MAX_TEAMS_BY_FORMAT[fmt]:
        raise ValueError("wrong number of teams")
    if fmt in ROUND_ROBINS:
        return _round_robin(team_ids, legs=2 if fmt == "double_round_robin" else 1)
    size = bracket_size(len(team_ids))
    k = size.bit_length() - 1  # number of winners-bracket rounds
    by_seed = {i + 1: t for i, t in enumerate(team_ids)}
    order = seed_order(size)
    out = []

    def add(side, rnd, pos, src1=None, src2=None, **teams):
        out.append({"key": (side, rnd, pos), "side": side, "round": rnd, "pos": pos,
                    "src1": src1, "src2": src2, "team1": teams.get("team1"), "team2": teams.get("team2")})

    for p in range(size // 2):
        add("W", 1, p, team1=by_seed.get(order[2 * p]), team2=by_seed.get(order[2 * p + 1]))
    for r in range(2, k + 1):
        for p in range(size >> r):
            add("W", r, p, (("W", r - 1, 2 * p), "W"), (("W", r - 1, 2 * p + 1), "W"))
    if fmt == "single_elim":
        return out

    # Losers bracket: 2k-2 rounds. Odd rounds pair up losers-bracket survivors (round 1 pairs
    # the first-round losers); even rounds bring in the losers of the next winners round,
    # in reverse order so teams don't meet again straight away.
    last = None
    if k >= 2:
        for p in range(size // 4):
            add("L", 1, p, (("W", 1, 2 * p), "L"), (("W", 1, 2 * p + 1), "L"))
        for j in range(1, k):
            n = size >> (j + 1)
            for p in range(n):
                add("L", 2 * j, p, (("L", 2 * j - 1, p), "W"), (("W", j + 1, n - 1 - p), "L"))
            if j < k - 1:
                for p in range(size >> (j + 2)):
                    add("L", 2 * j + 1, p, (("L", 2 * j, 2 * p), "W"), (("L", 2 * j, 2 * p + 1), "W"))
        last = (("L", 2 * k - 2, 0), "W")
    else:  # two teams: the first-round loser goes straight to the grand final
        last = (("W", 1, 0), "L")
    add("F", 1, 0, (("W", k, 0), "W"), last)
    add("F", 2, 0, (("F", 1, 0), "W"), (("F", 1, 0), "L"))  # reset final, only if needed
    return out


def _round_robin(team_ids, legs):
    """Circle method: one team stays put, the rest rotate, so every pair meets once per leg
    and nobody plays twice in a round. With an odd count one team sits out each round.
    Side "R"; every slot is a draw slot. The second leg swaps team1/team2."""
    ts = list(team_ids) + ([None] if len(team_ids) % 2 else [])
    n = len(ts)
    out = []
    for leg in range(legs):
        ring = list(ts)
        for r in range(n - 1):
            rnd, pos = leg * (n - 1) + r + 1, 0
            for i in range(n // 2):
                a, b = ring[i], ring[n - 1 - i]
                if a is None or b is None:
                    continue
                if (r + i) % 2:  # spread who is listed first
                    a, b = b, a
                if leg:
                    a, b = b, a
                out.append({"key": ("R", rnd, pos), "side": "R", "round": rnd, "pos": pos,
                            "src1": None, "src2": None, "team1": a, "team2": b})
                pos += 1
            ring = [ring[0], ring[-1]] + ring[1:-1]
    return out


def number(matches):
    """Give every match that will be played a number (1, 2, 3...) in a sensible playing
    order: by how deep in the bracket it is, winners side first. Byes get no number,
    including later losers-bracket matches that a first-round bye leaves one team short.
    Takes build() output. Returns {key: number}."""
    depth, empty, playable = {}, {}, []  # empty: key -> (winner is surely nobody, loser is)
    for m in matches:
        d, slot_empty = 0, []
        for i in (1, 2):
            src = m[f"src{i}"]
            if src:
                d = max(d, depth[src[0]] + 1)
                slot_empty.append(empty[src[0]][0 if src[1] == "W" else 1])
            else:
                slot_empty.append(m[f"team{i}"] is None)
        depth[m["key"]] = d
        if any(slot_empty) and m["side"] != "F":
            empty[m["key"]] = (all(slot_empty), True)  # a bye: nobody loses it
        else:
            empty[m["key"]] = (False, False)
            playable.append(m)
    side_rank = {"R": 0, "W": 0, "L": 1, "F": 2}
    playable.sort(key=lambda m: (depth[m["key"]], side_rank[m["side"]], m["round"], m["pos"]))
    return {m["key"]: i + 1 for i, m in enumerate(playable)}


def resolve(matches, seeds=None):
    """Fill in team1, team2, state and winner for every match, in place.
    Each match needs: key, side, round, src1, src2, team1/team2 (draw slots only) and
    winner (the recorded winner, or None). A recorded winner that is no longer one of the
    match's two teams is dropped (winner set to None, `dropped` set True).
    Matches must be in build() order. Returns the champion's team id, or None (round robin:
    the top of the standings once every match is played; `seeds` breaks a full tie)."""
    res = {}  # key -> (finished, winner, loser)
    for m in matches:
        slots = []
        for i in (1, 2):
            src = m[f"src{i}"]
            if src is None:
                slots.append((True, m[f"team{i}"]))
            else:
                fin, win, lose = res[src[0]]
                slots.append((fin, (win if src[1] == "W" else lose) if fin else None))
        (ok1, t1), (ok2, t2) = slots
        m["team1"], m["team2"] = t1, t2
        recorded, m["dropped"] = m.get("winner"), False
        m["winner"] = None

        if m["side"] == "F" and m["round"] == 2:
            gf = res[m["src1"][0]]
            gf_team1 = next(x["team1"] for x in matches if x["key"] == m["src1"][0])
            if gf[0] and gf[1] == gf_team1:  # winners-bracket team won: no reset needed
                m["team1"] = m["team2"] = None
                m["state"], m["dropped"] = SKIPPED, recorded is not None
                res[m["key"]] = (True, gf[1], None)
                continue

        if not (ok1 and ok2):
            m["state"] = WAITING
            m["dropped"] = recorded is not None
            res[m["key"]] = (False, None, None)
        elif t1 is not None and t2 is not None:
            if recorded in (t1, t2):
                m["state"], m["winner"] = DONE, recorded
                res[m["key"]] = (True, recorded, t2 if recorded == t1 else t1)
            else:
                m["state"], m["dropped"] = READY, recorded is not None
                res[m["key"]] = (False, None, None)
        else:
            through = t1 if t1 is not None else t2
            m["state"], m["winner"] = BYE, through
            res[m["key"]] = (True, through, None)

    if matches and matches[0]["side"] == "R":
        return round_robin_champion(matches, seeds)
    final = matches[-1]
    fin, win, _ = res[final["key"]]
    return win if fin else None


# ---- scores ----

_GAME = re.compile(r"(\d{1,3})\s*(?:-|–|—|:|to)\s*(\d{1,3})", re.ASCII)


def _whole(x):
    """An int from an int or a string of ASCII digits; anything else raises ValueError."""
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    if isinstance(x, str) and x.strip().isascii() and x.strip().isdigit():
        return int(x)
    raise ValueError(x)


def parse_score(score):
    """A score as a list of (team1 points, team2 points) games, from text ("11-7, 9-11") or
    from pairs. Returns (games, error); games is [] for no score. Each game needs a winner
    (no level games), points 0 to MAX_POINTS, at most MAX_GAMES games."""
    if score is None or score == "" or score == []:
        return [], None
    if isinstance(score, str):
        rest = _GAME.sub("", score)
        if re.sub(r"[\s,;/]", "", rest, flags=re.ASCII):
            return None, "Write the score as points per game, e.g. 11-7, 9-11, 11-5."
        pairs = _GAME.findall(score)
    else:
        pairs = list(score)
    if len(pairs) > MAX_GAMES:
        return None, f"A match has at most {MAX_GAMES} games."
    games = []
    for pair in pairs:
        try:
            a, b = (_whole(x) for x in pair)
        except (TypeError, ValueError):
            return None, "Scores must be whole numbers."
        if not (0 <= a <= MAX_POINTS and 0 <= b <= MAX_POINTS):
            return None, f"A game score must be between 0 and {MAX_POINTS}."
        if a == b:
            return None, "A game can't end level. Check the score."
        games.append((a, b))
    return games, None


def format_score(games):
    """[(11, 7), (9, 11)] -> "11-7, 9-11" (or None for no games)."""
    return ", ".join(f"{a}-{b}" for a, b in games) or None


def games_of(m):
    """The parsed games of a match's stored score, team1 first, or [] for none or an
    unreadable old score. Scores saved before 2026-12-20 were free text, often winner
    first: when a played match's score says the other team won, it is read flipped, and
    dropped if that doesn't fit either."""
    games, err = parse_score(m.get("score"))
    if err or not games:
        return []
    if m.get("state") == DONE and m.get("winner") is not None:
        slot = 1 if m["winner"] == m["team1"] else 2
        if score_winner(games) != slot:
            flipped = [(b, a) for a, b in games]
            return flipped if score_winner(flipped) == slot else []
    return games


def score_winner(games):
    """1 or 2: the slot that won more games; None if no games or level."""
    w1 = sum(a > b for a, b in games)
    w2 = len(games) - w1
    return 1 if w1 > w2 else 2 if w2 > w1 else None


# ---- round robin standings ----

def standings(matches, seeds=None):
    """Round robin table, best first: [{team, rank, played, won, lost, games_won, games_lost,
    points_for, points_against, diff}]. Order: see TIEBREAKERS. `seeds` is the team ids in
    seed order (default and for teams missing from it: lowest id first). `level` marks teams only the seed separates.
    Takes resolved matches."""
    playing = {t for m in matches for t in (m["team1"], m["team2"]) if t is not None}
    teams = [t for t in (seeds or []) if t in playing]
    teams += sorted(playing - set(teams))
    row = {t: {"team": t, "played": 0, "won": 0, "lost": 0, "games_won": 0, "games_lost": 0,
               "points_for": 0, "points_against": 0} for t in teams}
    beat = {}  # (winner, loser) -> times
    for m in matches:
        if m["state"] != DONE:
            continue
        w = m["winner"]
        l = m["team2"] if w == m["team1"] else m["team1"]
        row[w]["won"] += 1
        row[l]["lost"] += 1
        beat[(w, l)] = beat.get((w, l), 0) + 1
        for g1, g2 in games_of(m):
            for t, mine, theirs in ((m["team1"], g1, g2), (m["team2"], g2, g1)):
                row[t]["points_for"] += mine
                row[t]["points_against"] += theirs
                row[t]["games_won" if mine > theirs else "games_lost"] += 1
    for r in row.values():
        r["played"] = r["won"] + r["lost"]
        r["diff"] = r["points_for"] - r["points_against"]

    seed_of = {t: i for i, t in enumerate(teams)}
    by_wins = {}
    for t in teams:
        by_wins.setdefault(row[t]["won"], []).append(t)

    def key(group):
        def k(t):
            h2h = sum(beat.get((t, o), 0) for o in group if o != t)
            r = row[t]
            return (-h2h, -r["diff"], -r["points_for"])
        return k

    out = []
    for wins in sorted(by_wins, reverse=True):
        group = by_wins[wins]
        k = key(group)
        for t in sorted(group, key=lambda t: (k(t), seed_of[t])):
            r = row[t]
            prev = out[-1] if out else None
            same = prev and prev["won"] == r["won"] and k(prev["team"]) == k(t)
            r["rank"] = len(out) + 1
            r["level"] = False  # True: only the seed separates it from a neighbour
            if same:
                r["level"] = prev["level"] = True
            out.append(r)
    return out


def round_robin_champion(matches, seeds=None):
    """Top of the table once every match is played, else None."""
    if any(m["state"] != DONE for m in matches):
        return None
    table = standings(matches, seeds)
    return table[0]["team"] if table else None


def round_name(fmt, side, rnd, size):
    """Column heading for a round."""
    k = size.bit_length() - 1
    if side == "R":
        return f"Round {rnd}"
    if side == "F":
        return "Grand final" if rnd == 1 else "Reset final (if needed)"
    if side == "L":
        return "Losers final" if rnd == 2 * k - 2 else f"Losers round {rnd}"
    left = k - rnd  # rounds after this one
    if left == 0:
        return "Winners final" if fmt == "double_elim" else "Final"
    if left == 1:
        return "Semifinals"
    if left == 2:
        return "Quarterfinals"
    return f"Round of {size >> (rnd - 1)}"


def tab_label(name):
    """Short round name for the round tabs on phones: "Quarterfinals" -> "Quarters"."""
    if name.startswith("Round of "):
        return "R" + name[9:]
    if name.startswith("Losers round "):
        return "L" + name[13:]
    return {"Quarterfinals": "Quarters", "Semifinals": "Semis",
            "Reset final (if needed)": "Reset final"}.get(name, name)


def sections(b):
    """Group a bracket's matches for the page:
    [(section title, [(round name, [match], [teams sitting out])])]."""
    if b["format"] in ROUND_ROBINS:
        return _rr_sections(b)
    titles = {"W": "Winners bracket", "L": "Losers bracket", "F": "Finals"}
    if b["format"] == "single_elim":
        titles["W"] = None
    out = []
    for side in ("W", "L", "F"):
        rounds = {}
        for m in b["matches"]:
            if m["side"] == side:
                rounds.setdefault(m["round"], []).append(m)
        if rounds:
            out.append((titles[side], [(round_name(b["format"], side, r, b["size"]),
                                        sorted(ms, key=lambda m: m["pos"]), [])
                                       for r, ms in sorted(rounds.items())]))
    return out


def _rr_sections(b):
    teams = {t for m in b["matches"] for t in (m["team1"], m["team2"])}
    rounds = {}
    for m in b["matches"]:
        rounds.setdefault(m["round"], []).append(m)
    per_leg = len(teams) - 1 + len(teams) % 2  # rounds in one leg
    legs = []
    for r, ms in sorted(rounds.items()):
        playing = {t for m in ms for t in (m["team1"], m["team2"])}
        leg = (r - 1) // per_leg
        if leg == len(legs):
            legs.append([])
        legs[leg].append((round_name(b["format"], "R", r, b["size"]),
                          sorted(ms, key=lambda m: m["pos"]), sorted(teams - playing)))
    if len(legs) == 1:
        return [(None, legs[0])]
    return [("First round robin", legs[0]), ("Second round robin", legs[1])]
