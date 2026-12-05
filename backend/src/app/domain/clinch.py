"""Conservative, deterministic playoff clinch and possible-seed calculations.

The search enumerates remaining non-cup head-to-head win/loss/tie outcomes in the final four
regular-season weeks. Weekly score-ranking VP components are bounded jointly across the league via
rank-sum conservation (``sum_{i in S} s_i`` bounded by the top/bottom ``|S|`` weekly rank awards),
coupled with per-game H2H score constraints (winners cannot take ``-1`` low score; losers cannot
take ``+2`` high score; tied pairs are bounded to ``[-1/2, +3/2]``) and division-winner ordering.
Points for is deliberately absent: level VP and wins at a decisive boundary leave both orderings
possible.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from fractions import Fraction
from itertools import product
from typing import Literal

type ClinchStatus = Literal["X", "X*", "Y", "Y*", "Z", "Z*", "E"]
type _BoundKey = tuple[Fraction, int]
type _PieceItem = tuple[Fraction, int, int, int]

_DEFAULT_NODE_CAP = 5_000
_OUTCOMES = (
    (Fraction(1), Fraction(0), 1, 0, Fraction(0), Fraction(2), Fraction(-1), Fraction(1)),
    (Fraction(0), Fraction(1), 0, 1, Fraction(-1), Fraction(1), Fraction(0), Fraction(2)),
    (
        Fraction(1, 2),
        Fraction(1, 2),
        0,
        0,
        Fraction(-1, 2),
        Fraction(3, 2),
        Fraction(-1, 2),
        Fraction(3, 2),
    ),
)


@dataclass(frozen=True)
class ClinchTeam:
    """Supply one team's exact completed-week VP, wins, and optional division."""

    team_id: int
    vp: Fraction
    wins: int
    division: str | None


@dataclass(frozen=True)
class ClinchMatchup:
    """Identify one scheduled regular-season slot; an absent away team is a bye."""

    week: int
    home_team_id: int
    away_team_id: int | None


@dataclass(frozen=True)
class PlayoffOutcome:
    """Proven playoff designation and conservative sorted possible seeds for one team."""

    clinch: ClinchStatus | None
    possible_seeds: tuple[int, ...] | None


@dataclass(frozen=True)
class _Game:
    home: int
    away: int


class _NodeCapExceeded(Exception):
    """Stop one candidate's search without turning an unknown outcome into a false guarantee."""


def compute_clinch_statuses(
    teams: Sequence[ClinchTeam],
    remaining_matchups: Sequence[ClinchMatchup],
    *,
    completed_weeks: Sequence[int],
    regular_season_length: int,
    playoff_team_count: int | None,
    cup_week: int | None,
    bye_count: int | None = None,
    node_cap: int = _DEFAULT_NODE_CAP,
) -> dict[int, ClinchStatus | None]:
    """Return each team's proven playoff designation, or None when it is not proven.

    No calculation is attempted with more than four unfinished regular-season weeks. Every
    unfinished week must contain every team exactly once (including explicit byes), and completed
    weeks must be a duplicate-free subset of the season. With two or more named divisions, division
    winners receive seeds 1..D ahead of remaining teams; zero or one division uses overall seeding.
    Invalid settings, partial division metadata, and exhausted node budgets conservatively produce
    no designation.

    Z means a locked #1 seed, Y a locked division winner (without locking #1, D >= 2), X any other
    locked playoff berth, and E eliminated. A ``*`` suffix (Z*, Y*, X*) marks a locked first-round
    bye (top ``bye_count`` seeds, inferred from ``playoff_team_count`` when omitted). Search is
    deterministic and performs no I/O. The node cap is per team; other teams keep any independently
    proven designations.
    """
    outcomes = compute_playoff_outcomes(
        teams,
        remaining_matchups,
        completed_weeks=completed_weeks,
        regular_season_length=regular_season_length,
        playoff_team_count=playoff_team_count,
        cup_week=cup_week,
        bye_count=bye_count,
        node_cap=node_cap,
    )
    return {team_id: outcome.clinch for team_id, outcome in outcomes.items()}


def compute_playoff_outcomes(
    teams: Sequence[ClinchTeam],
    remaining_matchups: Sequence[ClinchMatchup],
    *,
    completed_weeks: Sequence[int],
    regular_season_length: int,
    playoff_team_count: int | None,
    cup_week: int | None,
    bye_count: int | None = None,
    node_cap: int = _DEFAULT_NODE_CAP,
) -> dict[int, PlayoffOutcome]:
    """Compute proven clinch designations and possible playoff seeds for every team.

    Possible seeds use the league's playoff seeding order (all ``D`` division winners seeded
    ``1..D`` ahead of remaining teams ``D+1..N`` when ``D >= 2``, or overall ``1..N`` otherwise,
    ordered by VP then wins without points for). Cheap root bounds run once past the regular
    season's halfway point (or in the final four weeks for short seasons), full H2H enumeration
    runs only with four or fewer weeks left, and possible seeds are withheld once the regular
    season is complete or while every team can still finish in every spot (1..N).
    """
    result: dict[int, PlayoffOutcome] = {
        team.team_id: PlayoffOutcome(clinch=None, possible_seeds=None) for team in teams
    }
    team_ids = frozenset(result)
    if not teams or len(team_ids) != len(teams):
        return result
    if any(team.wins < 0 for team in teams):
        return result
    if not _positive_int(regular_season_length) or not _positive_int(node_cap):
        return result
    if (
        playoff_team_count is None
        or not _positive_int(playoff_team_count)
        or playoff_team_count > len(teams)
    ):
        return result

    if len(set(completed_weeks)) != len(completed_weeks) or any(
        not _positive_int(week) or week > regular_season_length for week in completed_weeks
    ):
        return result
    completed = frozenset(completed_weeks)
    remaining_weeks = tuple(
        week for week in range(1, regular_season_length + 1) if week not in completed
    )
    remaining_count = len(remaining_weeks)
    past_halfway = 2 * len(completed) > regular_season_length
    compute_clinch = remaining_count <= 4
    compute_seeds = (0 < remaining_count <= 4) or (remaining_count > 4 and past_halfway)
    if not compute_clinch and not compute_seeds:
        return result
    if cup_week is not None and (not _positive_int(cup_week) or cup_week > regular_season_length):
        return result

    division_names = frozenset(team.division for team in teams if team.division is not None)
    division_count = len(division_names)
    if division_count >= 1 and any(team.division is None for team in teams):
        return result
    if division_count >= 2 and playoff_team_count < division_count:
        return result
    resolved_byes = _resolve_bye_count(
        bye_count,
        playoff_team_count=playoff_team_count,
        division_count=division_count,
    )
    if resolved_byes is None:
        return result
    if not _valid_schedule(remaining_matchups, remaining_weeks, team_ids):
        return result

    ordered_teams = tuple(sorted(teams, key=lambda team: team.team_id))
    games = tuple(
        _Game(matchup.home_team_id, matchup.away_team_id)
        for matchup in sorted(
            remaining_matchups,
            key=lambda matchup: (
                matchup.week,
                matchup.home_team_id,
                matchup.away_team_id or -1,
            ),
        )
        if matchup.week != cup_week and matchup.away_team_id is not None
    )

    clinches: dict[int, ClinchStatus | None] = {}
    seed_masks: dict[int, int] = {}
    for candidate in range(len(ordered_teams)):
        team_id = ordered_teams[candidate].team_id
        search = _CandidateSearch(
            ordered_teams,
            games,
            candidate=candidate,
            remaining_week_count=remaining_count,
            playoff_team_count=playoff_team_count,
            division_count=division_count,
            bye_count=resolved_byes,
            node_cap=node_cap,
        )
        clinch, seed_mask = search.run(
            compute_seeds=compute_seeds,
            allow_enumeration=remaining_count <= 4,
        )
        clinches[team_id] = clinch
        if seed_mask is not None:
            seed_masks[team_id] = seed_mask

    full_mask = (1 << len(ordered_teams)) - 1
    show_seeds = compute_seeds and any(mask != full_mask for mask in seed_masks.values())
    return {
        team.team_id: PlayoffOutcome(
            clinch=clinches[team.team_id],
            possible_seeds=_seeds_from_mask(seed_masks[team.team_id]) if show_seeds else None,
        )
        for team in teams
    }


def _positive_int(value: object) -> bool:
    """Reject booleans and non-positive values where a positive integer is required."""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _resolve_bye_count(
    bye_count: int | None,
    *,
    playoff_team_count: int,
    division_count: int,
) -> int | None:
    """Validate an explicit bye count or derive it from playoff_team_count and division count."""
    max_byes = division_count if division_count >= 2 else min(2, playoff_team_count)
    if bye_count is not None:
        if isinstance(bye_count, bool) or not isinstance(bye_count, int):
            return None
        if bye_count < 0 or bye_count > playoff_team_count or bye_count > max_byes:
            return None
        return bye_count
    bracket_size = 1 << (playoff_team_count - 1).bit_length()
    bracket_byes = max(0, bracket_size - playoff_team_count)
    return min(max_byes, bracket_byes)


def _range_mask(low_seed: int, high_seed: int) -> int:
    """Return a 1-indexed bitmask covering inclusive seeds [low_seed, high_seed]."""
    return ((1 << (high_seed - low_seed + 1)) - 1) << (low_seed - 1)


def _seeds_from_mask(seed_mask: int) -> tuple[int, ...]:
    """Decode a 1-indexed seed bitmask into ascending seed integers."""
    seeds: list[int] = []
    remaining = seed_mask
    while remaining:
        lsb = remaining & -remaining
        seeds.append(lsb.bit_length())
        remaining ^= lsb
    return tuple(seeds)


def _clip_for_clinch(
    seed_mask: int,
    *,
    clinch: ClinchStatus | None,
    playoff_team_count: int,
    division_count: int,
    bye_count: int,
) -> int:
    """Keep fallback root masks aligned with any badge proven by clinch-only search."""
    if clinch is None:
        return seed_mask
    if clinch.endswith("*"):
        return seed_mask & _range_mask(1, bye_count)
    if clinch == "Y":
        return seed_mask & _range_mask(1, division_count)
    playoff_mask = _range_mask(1, playoff_team_count)
    if clinch == "X":
        return seed_mask & playoff_mask
    # Remaining fallback badge is "E" ("Z" requires node_mask == 1 and settles <= seed_mask).
    return seed_mask & ~playoff_mask


def _valid_schedule(
    matchups: Sequence[ClinchMatchup], weeks: Sequence[int], team_ids: frozenset[int]
) -> bool:
    """Require exactly one explicit slot for every team in every unfinished week."""
    expected_weeks = frozenset(weeks)
    participants: dict[int, list[int]] = {week: [] for week in weeks}
    for matchup in matchups:
        if matchup.week not in expected_weeks or matchup.home_team_id not in team_ids:
            return False
        if matchup.away_team_id is not None and (
            matchup.away_team_id not in team_ids or matchup.away_team_id == matchup.home_team_id
        ):
            return False
        participants[matchup.week].append(matchup.home_team_id)
        if matchup.away_team_id is not None:
            participants[matchup.week].append(matchup.away_team_id)
    return all(
        len(participants[week]) == len(team_ids) and frozenset(participants[week]) == team_ids
        for week in weeks
    )


@dataclass(frozen=True)
class _NodeState:
    """Per-team key bounds and joint rank-sum polymatroid limits at one search node."""

    fixed_vp: list[Fraction]
    w_lo: list[int]
    w_hi: list[int]
    d_lo: list[Fraction]
    d_hi: list[Fraction]
    lower_sums: list[Fraction]
    upper_sums: list[Fraction]


def _score_upper_sums(n_teams: int, remaining_week_count: int) -> tuple[Fraction, ...]:
    """Return cumulative weekly score-VP upper caps ``U_score[0..N]`` over ``R`` weeks."""
    if n_teams <= 1:
        return tuple(Fraction(0) for _ in range(n_teams + 1))
    cutoff = n_teams // 2
    return tuple(
        Fraction(0)
        if k == 0
        else Fraction(remaining_week_count * (1 + min(k, cutoff) - (1 if k == n_teams else 0)))
        for k in range(n_teams + 1)
    )


def _node_poly_bounds(
    n_teams: int,
    remaining_week_count: int,
    unplayed: Sequence[int],
    games_remaining: int,
    u_score: Sequence[Fraction],
) -> tuple[list[Fraction], list[Fraction]]:
    """Combine score-VP polymatroid bounds with unplayed-game H2H conservation caps."""
    if n_teams <= 1:
        zeros = [Fraction(0), Fraction(0)]
        return zeros, list(zeros)
    pref_u = [0]
    for count in sorted(unplayed, reverse=True):
        pref_u.append(pref_u[-1] + count)
    upper = [
        u_score[k] + min(games_remaining, pref_u[k]) if k > 0 else Fraction(0)
        for k in range(n_teams + 1)
    ]
    total = Fraction(remaining_week_count * (n_teams // 2) + games_remaining)
    lower = [total - upper[n_teams - k] for k in range(n_teams + 1)]
    return lower, upper


def _solve_1d_convex(
    t_lo: Fraction,
    t_hi: Fraction,
    eval_fn: Callable[[Fraction], _PieceItem],
) -> bool:
    """Return True iff convex piecewise-linear ``eval_fn(t) <= (0, 0)`` on ``[t_lo, t_hi]``.

    Slopes of ``eval_fn`` are integers bounded by ``[-N, +N]``, so each tangent intersection
    strictly tightens ``sb_l - sa_r`` by at least ``1`` until either ``<= 0`` or strict
    positivity is proved.
    """
    va, ea, _, sa_r = eval_fn(t_lo)
    if (va, ea) <= (Fraction(0), 0):
        return True
    if sa_r >= 0 or t_lo == t_hi:
        return False
    vb, eb, sb_l, _ = eval_fn(t_hi)
    if (vb, eb) <= (Fraction(0), 0):
        return True
    if sb_l <= 0:
        return False

    a, b = t_lo, t_hi
    while True:
        t_int = (vb - sb_l * b - (va - sa_r * a)) / (sa_r - sb_l)
        lb_v = va + sa_r * (t_int - a)
        if lb_v > 0 or (lb_v == 0 and (ea > 0 or eb > 0)):
            return False
        vm, em, sm_l, sm_r = eval_fn(t_int)
        if (vm, em) <= (Fraction(0), 0):
            return True
        if sm_l <= 0 <= sm_r:
            return False
        if sm_r < 0:
            a, va, ea, sa_r = t_int, vm, em, sm_r
        else:
            b, vb, eb, sb_l = t_int, vm, em, sm_l


def _eval_phi(
    lo_items: list[_PieceItem],
    hi_items: list[_PieceItem],
    lower_sums: Sequence[Fraction],
    upper_sums: Sequence[Fraction],
) -> _PieceItem:
    """Evaluate max polymatroid box violation and left/right slopes at one scalar ``t``."""
    n_teams = len(lo_items)
    lo_r = sorted(lo_items, key=lambda item: (item[0], item[1], item[3]), reverse=True)
    lo_l = sorted(lo_items, key=lambda item: (item[0], item[1], -item[2]), reverse=True)
    hi_r = sorted(hi_items, key=lambda item: (item[0], item[1], item[3]))
    hi_l = sorted(hi_items, key=lambda item: (item[0], item[1], -item[2]))
    best_ve = (lo_r[0][0] - upper_sums[1], lo_r[0][1])
    min_sl = lo_l[0][2]
    max_sr = lo_r[0][3]
    svr = svl = hvr = hvl = Fraction(0)
    ser = sel = her = hel = 0
    sr = sl = hsr = hsl = 0
    for r in range(1, n_teams + 1):
        ir_l, il_l = lo_r[r - 1], lo_l[r - 1]
        svr += ir_l[0]
        ser += ir_l[1]
        sr += ir_l[3]
        svl += il_l[0]
        sel += il_l[1]
        sl += il_l[2]
        ir_h, il_h = hi_r[r - 1], hi_l[r - 1]
        hvr += ir_h[0]
        her += ir_h[1]
        hsr += ir_h[3]
        hvl += il_h[0]
        hel += il_h[1]
        hsl += il_h[2]
        candidates = (
            (svr - upper_sums[r], ser, sl, sr),
            (lower_sums[r] - hvr, -her, -hsl, -hsr),
        )
        for v, e, c_sl, c_sr in candidates:
            ve = (v, e)
            if ve > best_ve:
                best_ve = ve
                min_sl = c_sl
                max_sr = c_sr
            elif ve == best_ve:
                min_sl = min(min_sl, c_sl)
                max_sr = max(max_sr, c_sr)
    return best_ve[0], best_ve[1], min_sl, max_sr


def _max_const_t(bound: _BoundKey, v: Fraction, e_req: int) -> _PieceItem:
    """Piecewise-linear ``max(bound, (t + diff, e_req))`` item with left/right slopes."""
    ve = (v, e_req)
    if ve > bound:
        return (v, e_req, 1, 1)
    if ve < bound:
        return (bound[0], bound[1], 0, 0)
    return (bound[0], bound[1], 0, 1)


def _min_const_t(bound: _BoundKey, v: Fraction, e_req: int) -> _PieceItem:
    """Piecewise-linear ``min(bound, (t + diff, e_req))`` item with left/right slopes."""
    ve = (v, e_req)
    if ve < bound:
        return (v, e_req, 1, 1)
    if ve > bound:
        return (bound[0], bound[1], 0, 0)
    return (bound[0], bound[1], 1, 0)


def _feasible_partition(
    cand: int,
    state: _NodeState,
    *,
    fixed_roles: dict[int, Literal["A_ge", "B_le"]],
    extra_los: dict[int, _BoundKey],
    extra_his: dict[int, _BoundKey],
    pool_indices: Sequence[int],
    k_in_a: int,
) -> bool:
    """Check if some candidate delta ``t`` lets ``fixed_roles`` and ``k_in_a`` pool teams hold."""
    n_teams = len(state.fixed_vp)
    eff_lo: list[_BoundKey] = [
        max((state.d_lo[j], 0), extra_los[j]) if j in extra_los else (state.d_lo[j], 0)
        for j in range(n_teams)
    ]
    eff_hi: list[_BoundKey] = [
        min((state.d_hi[j], 0), extra_his[j]) if j in extra_his else (state.d_hi[j], 0)
        for j in range(n_teams)
    ]

    t_lo = eff_lo[cand][0]
    t_hi = eff_hi[cand][0]
    for j, role in fixed_roles.items():
        diff = state.fixed_vp[cand] - state.fixed_vp[j]
        if role == "A_ge":
            t_hi = min(t_hi, eff_hi[j][0] - diff)
        else:
            t_lo = max(t_lo, eff_lo[j][0] - diff)

    p_len = len(pool_indices)
    if p_len > 0:
        pool_ubs = sorted(
            (eff_hi[j][0] - (state.fixed_vp[cand] - state.fixed_vp[j]) for j in pool_indices),
            reverse=True,
        )
        pool_lbs = sorted(
            eff_lo[j][0] - (state.fixed_vp[cand] - state.fixed_vp[j]) for j in pool_indices
        )
        if k_in_a > 0:
            t_hi = min(t_hi, pool_ubs[k_in_a - 1])
        if p_len - k_in_a > 0:
            t_lo = max(t_lo, pool_lbs[p_len - k_in_a - 1])
    if t_lo > t_hi:
        return False

    breakpoints = {t_lo, t_hi}
    for j in pool_indices:
        diff = state.fixed_vp[cand] - state.fixed_vp[j]
        for bound in (eff_lo[j][0] - diff, eff_hi[j][0] - diff):
            if t_lo < bound < t_hi:
                breakpoints.add(bound)
    pts = sorted(breakpoints)
    pool_set = frozenset(pool_indices)

    def eval_at(t: Fraction) -> _PieceItem:
        lo_list: list[_PieceItem] = [(t, 0, 1, 1)]
        hi_list: list[_PieceItem] = [(t, 0, 1, 1)]
        for j in range(n_teams):
            if j == cand:
                continue
            role = fixed_roles.get(j)
            if role is not None:
                diff = state.fixed_vp[cand] - state.fixed_vp[j]
                if role == "A_ge":
                    e_req = 0 if state.w_hi[j] >= state.w_lo[cand] else 1
                    v = t + diff
                    if (v, e_req) > eff_hi[j]:
                        return (v - eff_hi[j][0], e_req - eff_hi[j][1], 1, 1)
                    lo_list.append(_max_const_t(eff_lo[j], v, e_req))
                    hi_list.append((eff_hi[j][0], eff_hi[j][1], 0, 0))
                else:
                    e_req = -1 if state.w_lo[j] > state.w_hi[cand] else 0
                    v = t + diff
                    if (v, e_req) < eff_lo[j]:
                        return (eff_lo[j][0] - v, eff_lo[j][1] - e_req, -1, -1)
                    lo_list.append((eff_lo[j][0], eff_lo[j][1], 0, 0))
                    hi_list.append(_min_const_t(eff_hi[j], v, e_req))
            elif j not in pool_set:
                lo_list.append((eff_lo[j][0], eff_lo[j][1], 0, 0))
                hi_list.append((eff_hi[j][0], eff_hi[j][1], 0, 0))

        forced_a: list[tuple[int, Fraction, int]] = []
        forced_b: list[tuple[int, Fraction, int]] = []
        ambig: list[tuple[int, Fraction, int, int]] = []
        for j in pool_indices:
            diff = state.fixed_vp[cand] - state.fixed_vp[j]
            e_a = 0 if state.w_hi[j] >= state.w_lo[cand] else 1
            e_b = -1 if state.w_lo[j] > state.w_hi[cand] else 0
            can_a = (t + diff, e_a) <= eff_hi[j]
            can_b = (t + diff, e_b) >= eff_lo[j]
            if can_a and not can_b:
                forced_a.append((j, diff, e_a))
            elif can_b and not can_a:
                forced_b.append((j, diff, e_b))
            else:
                ambig.append((j, diff, e_a, e_b))

        need_a = k_in_a - len(forced_a)
        need_b = (p_len - k_in_a) - len(forced_b)
        if need_a < 0:
            return (Fraction(-need_a), 0, -1, -1)
        if need_b < 0:
            return (Fraction(-need_b), 0, 1, 1)
        for j, diff, e_a in forced_a:
            lo_list.append(_max_const_t(eff_lo[j], t + diff, e_a))
            hi_list.append((eff_hi[j][0], eff_hi[j][1], 0, 0))
        for j, diff, e_b in forced_b:
            lo_list.append((eff_lo[j][0], eff_lo[j][1], 0, 0))
            hi_list.append(_min_const_t(eff_hi[j], t + diff, e_b))
        if ambig:
            a_los = sorted(
                (_max_const_t(eff_lo[j], t + diff, e_a) for j, diff, e_a, _ in ambig),
                key=lambda item: (item[0], item[1]),
            )
            b_los = sorted(
                ((eff_lo[j][0], eff_lo[j][1], 0, 0) for j, _, _, _ in ambig),
                key=lambda item: (item[0], item[1]),
            )
            a_his = sorted(
                ((eff_hi[j][0], eff_hi[j][1], 0, 0) for j, _, _, _ in ambig),
                key=lambda item: (item[0], item[1]),
                reverse=True,
            )
            b_his = sorted(
                (_min_const_t(eff_hi[j], t + diff, e_b) for j, diff, _, e_b in ambig),
                key=lambda item: (item[0], item[1]),
                reverse=True,
            )
            lo_list.extend(a_los[:need_a])
            lo_list.extend(b_los[:need_b])
            hi_list.extend(a_his[:need_a])
            hi_list.extend(b_his[:need_b])
        return _eval_phi(lo_list, hi_list, state.lower_sums, state.upper_sums)

    for index in range(len(pts)):
        a = pts[index]
        b = pts[index + 1] if index + 1 < len(pts) else a
        if _solve_1d_convex(a, b, eval_at):
            return True
    return False


class _CandidateSearch:
    """Prove or refute one candidate's outcomes with bounded depth-first H2H search."""

    def __init__(
        self,
        teams: Sequence[ClinchTeam],
        games: Sequence[_Game],
        *,
        candidate: int,
        remaining_week_count: int,
        playoff_team_count: int,
        division_count: int,
        bye_count: int,
        node_cap: int,
    ) -> None:
        self._teams = teams
        candidate_id = teams[candidate].team_id
        # Explore the candidate's own games first so bounds widen and settle earlier.
        self._games = tuple(
            sorted(
                games,
                key=lambda game: 0 if game.home == candidate_id or game.away == candidate_id else 1,
            )
        )
        self._candidate = candidate
        self._remaining_week_count = remaining_week_count
        self._playoff_team_count = playoff_team_count
        self._division_count = division_count
        self._bye_count = bye_count
        self._node_cap = node_cap
        self._index = {team.team_id: index for index, team in enumerate(teams)}
        self._full_mask = (1 << len(teams)) - 1
        self._u_score = _score_upper_sums(len(teams), remaining_week_count)
        candidate_div = teams[candidate].division
        self._own_opps = tuple(
            index
            for index, team in enumerate(teams)
            if team.division == candidate_div and index != candidate
        )
        other_divs: dict[str | None, list[int]] = {}
        for index, team in enumerate(teams):
            if team.division != candidate_div:
                other_divs.setdefault(team.division, []).append(index)
        self._other_div_groups = tuple(tuple(indices) for indices in other_divs.values())
        self._initial_unplayed = [0] * len(teams)
        for game in self._games:
            self._initial_unplayed[self._index[game.home]] += 1
            self._initial_unplayed[self._index[game.away]] += 1
        self._reset_search_state()

    def _reset_search_state(self) -> None:
        """Reset mutable DFS counters before starting a search pass."""
        n_teams = len(self._teams)
        self._unplayed = list(self._initial_unplayed)
        self._decided_games = [0] * n_teams
        self._decided_s_min = [Fraction(0)] * n_teams
        self._decided_s_max = [Fraction(0)] * n_teams
        self._h2h_vp = [Fraction(0)] * n_teams
        self._h2h_wins = [0] * n_teams
        self._nodes = 0
        self._seed_mask = 0
        self._possible_playoff = False
        self._all_playoff = True
        self._all_division = self._division_count >= 2
        self._all_bye = self._bye_count > 0
        self._all_top = True

    def run(
        self,
        *,
        compute_seeds: bool,
        allow_enumeration: bool,
    ) -> tuple[ClinchStatus | None, int | None]:
        """Compute clinch status and/or achievable seed bitmask within the configured bounds."""
        root_state = self._node_state(0)
        root_mask = self._possible_mask(root_state, self._full_mask)

        if not allow_enumeration:
            return None, root_mask

        if not compute_seeds:
            # Finished regular season (remaining_week_count == 0): root bounds are exact.
            return self._clinch_from_seed_mask(root_mask), None

        try:
            self._visit_seed_mask(0)
        except _NodeCapExceeded:
            clinch = self._run_clinch_only()
            return clinch, _clip_for_clinch(
                root_mask,
                clinch=clinch,
                playoff_team_count=self._playoff_team_count,
                division_count=self._division_count,
                bye_count=self._bye_count,
            )

        return self._clinch_from_seed_mask(self._seed_mask), self._seed_mask

    def _clinch_from_seed_mask(self, seed_mask: int) -> ClinchStatus | None:
        """Map exact conservative achievable seed mask to Z/Y/X/E (with * for locked bye)."""
        playoff_mask = _range_mask(1, self._playoff_team_count)
        if (seed_mask & playoff_mask) == 0:
            return "E"
        max_seed = seed_mask.bit_length()
        if max_seed == 1:
            return "Z*" if self._bye_count > 0 else "Z"
        if self._division_count >= 2 and max_seed <= self._division_count:
            return "Y*" if max_seed <= self._bye_count else "Y"
        if max_seed <= self._playoff_team_count:
            return "X*" if max_seed <= self._bye_count else "X"
        return None

    def _run_clinch_only(self) -> ClinchStatus | None:
        """Fallback early-exit clinch search when full seed-mask enumeration hits node_cap."""
        self._reset_search_state()
        try:
            self._visit_clinch(0)
        except _NodeCapExceeded:
            return None
        if not self._possible_playoff:
            return "E"
        if self._all_top:  # pragma: no cover - AC-PC-09: Z proves in <= seed_mask nodes
            return "Z*" if self._bye_count > 0 else "Z"
        if self._division_count >= 2 and self._all_division:
            return "Y*" if self._all_bye else "Y"
        if self._all_playoff:
            return "X*" if self._all_bye else "X"
        return None

    def _visit_seed_mask(self, game_index: int) -> None:
        self._nodes += 1
        if self._nodes > self._node_cap:
            raise _NodeCapExceeded

        state = self._node_state(game_index)
        needed = self._full_mask & ~self._seed_mask
        new_bits = self._possible_mask(state, needed)
        if new_bits == 0:
            return
        if game_index == len(self._games):
            self._seed_mask |= new_bits
            return
        if new_bits.bit_count() == 1 and (
            self._seed_mask == 0 or self._possible_mask(state, self._seed_mask) == 0
        ):
            self._seed_mask |= new_bits
            return

        self._branch_game(game_index, self._visit_seed_mask, stop_mask=new_bits)

    def _visit_clinch(self, game_index: int) -> None:
        self._nodes += 1
        if self._nodes > self._node_cap:
            raise _NodeCapExceeded

        state = self._node_state(game_index)
        node_mask = self._possible_mask(state, self._full_mask)
        worst_max = node_mask.bit_length()
        definite_playoff = worst_max <= self._playoff_team_count
        division_winner = self._division_count >= 2 and worst_max <= self._division_count
        bye_locked = worst_max <= self._bye_count
        top_seed = worst_max == 1
        if definite_playoff:
            self._possible_playoff = True

        best_possible: bool | None = None
        if not self._possible_playoff:
            best_min = (node_mask & -node_mask).bit_length()
            best_possible = best_min <= self._playoff_team_count
            if not best_possible:
                self._all_playoff = False
                self._all_division = False
                self._all_bye = False
                self._all_top = False

        if game_index == len(self._games):
            self._all_playoff = self._all_playoff and definite_playoff
            self._all_division = self._all_division and division_winner
            self._all_bye = self._all_bye and bye_locked
            self._all_top = self._all_top and top_seed
            if best_possible is not None:
                self._possible_playoff = best_possible
            return

        if not self._clinch_branch_needed(
            definite_playoff=definite_playoff,
            division_winner=division_winner,
            bye_locked=bye_locked,
            top_seed=top_seed,
            best_possible=bool(best_possible),
        ):
            return

        self._branch_game(
            game_index,
            self._visit_clinch,
            stop_check=lambda: (
                not self._clinch_branch_needed(
                    definite_playoff=definite_playoff,
                    division_winner=division_winner,
                    bye_locked=bye_locked,
                    top_seed=top_seed,
                    best_possible=bool(best_possible),
                )
                or self._resolved_unknown()
            ),
        )

    def _clinch_branch_needed(
        self,
        *,
        definite_playoff: bool,
        division_winner: bool,
        bye_locked: bool,
        top_seed: bool,
        best_possible: bool,
    ) -> bool:
        """Return True while the clinch flags can still change inside this subtree."""
        return (
            (self._all_playoff and not definite_playoff)
            or (self._division_count >= 2 and self._all_division and not division_winner)
            or (self._all_bye and not bye_locked)
            or (self._all_top and not top_seed)
            or (not self._possible_playoff and best_possible)
        )

    def _branch_game(
        self,
        game_index: int,
        visitor: Callable[[int], None],
        *,
        stop_mask: int = 0,
        stop_check: Callable[[], bool] | None = None,
    ) -> None:
        """Try home-win, away-win, and tie outcomes for ``self._games[game_index]``."""
        game = self._games[game_index]
        home = self._index[game.home]
        away = self._index[game.away]
        self._unplayed[home] -= 1
        self._unplayed[away] -= 1
        self._decided_games[home] += 1
        self._decided_games[away] += 1
        for home_vp, away_vp, home_win, away_win, hs_lo, hs_hi, as_lo, as_hi in _OUTCOMES:
            self._h2h_vp[home] += home_vp
            self._h2h_vp[away] += away_vp
            self._h2h_wins[home] += home_win
            self._h2h_wins[away] += away_win
            self._decided_s_min[home] += hs_lo
            self._decided_s_max[home] += hs_hi
            self._decided_s_min[away] += as_lo
            self._decided_s_max[away] += as_hi
            visitor(game_index + 1)
            self._h2h_vp[home] -= home_vp
            self._h2h_vp[away] -= away_vp
            self._h2h_wins[home] -= home_win
            self._h2h_wins[away] -= away_win
            self._decided_s_min[home] -= hs_lo
            self._decided_s_max[home] -= hs_hi
            self._decided_s_min[away] -= as_lo
            self._decided_s_max[away] -= as_hi
            if stop_mask and (stop_mask & ~self._seed_mask) == 0:
                break
            if stop_check is not None and stop_check():
                break
        self._unplayed[home] += 1
        self._unplayed[away] += 1
        self._decided_games[home] -= 1
        self._decided_games[away] -= 1

    def _resolved_unknown(self) -> bool:
        """Stop once a possible berth and no possible clinch make the result definitely None."""
        division_open = self._division_count >= 2 and self._all_division
        return (
            self._possible_playoff
            and not self._all_top
            and not self._all_playoff
            and not division_open
        )

    def _node_state(self, game_index: int) -> _NodeState:
        """Build per-team H2H/score bounds and rank-sum polymatroid limits for this node."""
        n_teams = len(self._teams)
        fixed_vp: list[Fraction] = []
        w_lo: list[int] = []
        w_hi: list[int] = []
        d_lo: list[Fraction] = []
        d_hi: list[Fraction] = []
        for index, team in enumerate(self._teams):
            fixed_vp.append(team.vp + self._h2h_vp[index])
            wins = team.wins + self._h2h_wins[index]
            unplayed = self._unplayed[index]
            w_lo.append(wins)
            w_hi.append(wins + unplayed)
            if n_teams == 1:
                d_lo.append(Fraction(0))
                d_hi.append(Fraction(0))
            else:
                free_weeks = self._remaining_week_count - self._decided_games[index]
                d_lo.append(self._decided_s_min[index] - free_weeks)
                d_hi.append(self._decided_s_max[index] + 2 * free_weeks + unplayed)
        lower_sums, upper_sums = _node_poly_bounds(
            n_teams,
            self._remaining_week_count,
            self._unplayed,
            len(self._games) - game_index,
            self._u_score,
        )
        return _NodeState(
            fixed_vp=fixed_vp,
            w_lo=w_lo,
            w_hi=w_hi,
            d_lo=d_lo,
            d_hi=d_hi,
            lower_sums=lower_sums,
            upper_sums=upper_sums,
        )

    def _possible_mask(self, state: _NodeState, target_mask: int) -> int:
        """Return achievable seeds in ``target_mask`` under box and polymatroid bounds."""
        low = [(state.fixed_vp[i] + state.d_lo[i], state.w_lo[i]) for i in range(len(self._teams))]
        high = [(state.fixed_vp[i] + state.d_hi[i], state.w_hi[i]) for i in range(len(self._teams))]
        if self._division_count >= 2:
            return self._possible_mask_multi_division(state, low, high, target_mask)
        pool = [index for index in range(len(self._teams)) if index != self._candidate]
        c_low, c_high = low[self._candidate], high[self._candidate]
        min_ahead = sum(1 for index in pool if low[index] > c_high)
        max_ahead = sum(1 for index in pool if high[index] >= c_low)
        needed = _range_mask(min_ahead + 1, max_ahead + 1) & target_mask
        if not needed:
            return 0
        found = 0
        for ahead_count in range(min_ahead, max_ahead + 1):
            bit = 1 << ahead_count
            if not (needed & bit):
                continue
            if _feasible_partition(
                self._candidate,
                state,
                fixed_roles={},
                extra_los={},
                extra_his={},
                pool_indices=pool,
                k_in_a=ahead_count,
            ):
                found |= bit
        return found

    def _possible_mask_multi_division(
        self,
        state: _NodeState,
        low: Sequence[tuple[Fraction, int]],
        high: Sequence[tuple[Fraction, int]],
        target_mask: int,
    ) -> int:
        """Return achievable seeds in ``target_mask`` for ``D >= 2`` divisions."""
        c = self._candidate
        c_low, c_high = low[c], high[c]
        other_low_maxes = [max(low[index] for index in group) for group in self._other_div_groups]
        other_high_maxes = [max(high[index] for index in group) for group in self._other_div_groups]
        own_low_max = max((low[index] for index in self._own_opps), default=None)
        own_high_max = max((high[index] for index in self._own_opps), default=None)

        cheap_mask = 0
        if own_low_max is None or c_high >= own_low_max:
            c_div_low = c_low if own_low_max is None else max(c_low, own_low_max)
            always_ahead = sum(1 for lo in other_low_maxes if lo > c_high)
            can_beat = sum(1 for hi in other_high_maxes if hi >= c_div_low)
            cheap_mask |= _range_mask(1 + always_ahead, 1 + can_beat)

        if own_high_max is not None and own_high_max >= c_low:
            c_wc_high = min(c_high, own_high_max)
            own_greater = max(0, sum(1 for index in self._own_opps if low[index] > c_wc_high) - 1)
            other_greater = sum(
                max(0, sum(1 for index in group if low[index] > c_wc_high) - 1)
                for group in self._other_div_groups
            )
            min_wc = self._division_count + 1 + own_greater + other_greater
            own_ge = max(0, sum(1 for index in self._own_opps if high[index] >= c_low) - 1)
            other_ge = sum(
                max(0, sum(1 for index in group if high[index] >= c_low) - 1)
                for group in self._other_div_groups
            )
            max_wc = self._division_count + 1 + own_ge + other_ge
            cheap_mask |= _range_mask(min_wc, max_wc)

        needed = cheap_mask & target_mask
        if not needed:
            return 0

        found = 0
        own_div_max_lo = max([c_low, *(low[index] for index in self._own_opps)])
        other_div_max_lo = [max(low[index] for index in group) for group in self._other_div_groups]

        def winner_extra_lo(w_j: int, max_vp_w: tuple[Fraction, int]) -> _BoundKey:
            max_vp, max_w = max_vp_w
            return (max_vp - state.fixed_vp[w_j], 0 if state.w_hi[w_j] >= max_w else 1)

        def member_max_hi(m_j: int, w_j: int) -> _BoundKey:
            return (
                state.fixed_vp[w_j] + state.d_hi[w_j] - state.fixed_vp[m_j],
                -1 if state.w_lo[m_j] > state.w_hi[w_j] else 0,
            )

        div_needed = needed & _range_mask(1, self._division_count)
        if div_needed and (own_low_max is None or c_high >= own_low_max):
            for pat in product((0, 1), repeat=len(self._other_div_groups)):
                bit = 1 << sum(pat)
                if not (div_needed & bit) or (found & bit):
                    continue
                fixed_base: dict[int, Literal["A_ge", "B_le"]] = {
                    index: "B_le" for index in self._own_opps
                }
                ahead_opts: list[tuple[tuple[Fraction, int], list[int]]] = []
                valid_pat = True
                for group, div_max_lo, flag in zip(
                    self._other_div_groups, other_div_max_lo, pat, strict=True
                ):
                    if flag == 0:
                        if div_max_lo > c_high:
                            valid_pat = False
                            break
                        for index in group:
                            fixed_base[index] = "B_le"
                    else:
                        opts = sorted(
                            (
                                index
                                for index in group
                                if high[index] >= div_max_lo and high[index] >= c_low
                            ),
                            key=high.__getitem__,
                            reverse=True,
                        )
                        if not opts:
                            valid_pat = False
                            break
                        ahead_opts.append((div_max_lo, opts))
                if not valid_pat:
                    continue
                c_extra = winner_extra_lo(c, own_div_max_lo)
                for picks in product(*(opts for _, opts in ahead_opts)) if ahead_opts else [()]:
                    fixed_roles = dict(fixed_base)
                    extra_los = {c: c_extra}
                    for (div_max_lo, _), winner in zip(ahead_opts, picks, strict=True):
                        fixed_roles[winner] = "A_ge"
                        extra_los[winner] = winner_extra_lo(winner, div_max_lo)
                    if _feasible_partition(
                        c,
                        state,
                        fixed_roles=fixed_roles,
                        extra_los=extra_los,
                        extra_his={},
                        pool_indices=(),
                        k_in_a=0,
                    ):
                        found |= bit
                        break

        wc_needed = needed & ~_range_mask(1, self._division_count)
        if wc_needed and own_high_max is not None and own_high_max >= c_low:
            own_winners = sorted(
                (
                    index
                    for index in self._own_opps
                    if high[index] >= own_div_max_lo and high[index] >= c_low
                ),
                key=high.__getitem__,
                reverse=True,
            )
            for w_own in own_winners:
                for pat in product((0, 1), repeat=len(self._other_div_groups)):
                    div_win_opts: list[list[int]] = []
                    valid_pat = True
                    for group, div_max_lo, flag in zip(
                        self._other_div_groups, other_div_max_lo, pat, strict=True
                    ):
                        if flag == 0 and div_max_lo > c_high:
                            valid_pat = False
                            break
                        winners = [index for index in group if high[index] >= div_max_lo]
                        if flag == 1:
                            winners = [index for index in winners if high[index] >= c_low]
                        if not winners:
                            valid_pat = False
                            break
                        div_win_opts.append(sorted(winners, key=high.__getitem__, reverse=True))
                    if not valid_pat:
                        continue
                    for other_winners in product(*div_win_opts):
                        wc_roles: dict[int, Literal["A_ge", "B_le"]] = {w_own: "A_ge"}
                        extra_los = {w_own: winner_extra_lo(w_own, own_div_max_lo)}
                        extra_his = {
                            index: member_max_hi(index, w_own)
                            for index in self._own_opps
                            if index != w_own
                        }
                        pool = [index for index in self._own_opps if index != w_own]
                        for group, div_max_lo, flag, w_d in zip(
                            self._other_div_groups,
                            other_div_max_lo,
                            pat,
                            other_winners,
                            strict=True,
                        ):
                            extra_los[w_d] = winner_extra_lo(w_d, div_max_lo)
                            if flag == 0:
                                for index in group:
                                    wc_roles[index] = "B_le"
                            else:
                                wc_roles[w_d] = "A_ge"
                                for index in group:
                                    if index != w_d:
                                        extra_his[index] = member_max_hi(index, w_d)
                                        pool.append(index)
                        c_ub_eff = min(c_high, high[w_own])
                        min_r = sum(1 for index in pool if low[index] > c_ub_eff)
                        for r in range(min_r, len(pool) + 1):
                            seed = self._division_count + 1 + r
                            bit = 1 << (seed - 1)
                            if not (wc_needed & bit) or (found & bit):
                                continue
                            if _feasible_partition(
                                c,
                                state,
                                fixed_roles=wc_roles,
                                extra_los=extra_los,
                                extra_his=extra_his,
                                pool_indices=pool,
                                k_in_a=r,
                            ):
                                found |= bit
                                wc_needed &= ~bit
                                if not wc_needed:
                                    return found
        return found
