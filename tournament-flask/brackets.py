"""Bracket shapes and results, with no database code (db.py stores what this builds).

A bracket is a list of matches. Each match has two slots. A slot is either filled at the
draw (a seeded team, or None for a bye) or fed by an earlier match: its winner ("W") or
its loser ("L"). `resolve` works out every slot from the draw plus the recorded winners,
so a corrected result flows through the whole bracket on its own.

Formats:
- single_elim: lose once and you're out.
- double_elim: lose once and you drop to the losers bracket; lose twice and you're out.
  The losers-bracket champion meets the winners-bracket champion in the grand final. If the
  losers-bracket team wins it, both teams have one loss, so a reset final decides it.
"""

FORMATS = {"single_elim": "Single elimination", "double_elim": "Double elimination"}
MIN_TEAMS = {"single_elim": 2, "double_elim": 3}
MAX_TEAMS = 128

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
    if not MIN_TEAMS[fmt] <= len(team_ids) <= MAX_TEAMS:
        raise ValueError("wrong number of teams")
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
    side_rank = {"W": 0, "L": 1, "F": 2}
    playable.sort(key=lambda m: (depth[m["key"]], side_rank[m["side"]], m["round"], m["pos"]))
    return {m["key"]: i + 1 for i, m in enumerate(playable)}


def resolve(matches):
    """Fill in team1, team2, state and winner for every match, in place.
    Each match needs: key, side, round, src1, src2, team1/team2 (draw slots only) and
    winner (the recorded winner, or None). A recorded winner that is no longer one of the
    match's two teams is dropped (winner set to None, `dropped` set True).
    Matches must be in build() order. Returns the champion's team id, or None."""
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

    final = matches[-1]
    fin, win, _ = res[final["key"]]
    return win if fin else None


def round_name(fmt, side, rnd, size):
    """Column heading for a round."""
    k = size.bit_length() - 1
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


def sections(b):
    """Group a bracket's matches for the page: [(section title, [(round name, [match])])]."""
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
                                        sorted(ms, key=lambda m: m["pos"]))
                                       for r, ms in sorted(rounds.items())]))
    return out
