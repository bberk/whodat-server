"""Conservative, deterministic playoff clinch and possible-seed calculations.

The search enumerates every remaining non-cup head-to-head win/loss/tie outcome in the final four
regular-season weeks. Score-ranking VP components are bounded at their feasible weekly extremes
(minimum -1, maximum +2 for a league with at least two teams). Those bounds relax cross-team score
correlation, which can widen a team's possible seeds or withhold a badge, but every feasible outcome
remains covered so the calculation never excludes a reachable seed or creates a false badge. Points
for is deliberately absent: level VP and wins at a decisive boundary leave both orderings possible.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Literal

type ClinchStatus = Literal["X", "X*", "Y", "Y*", "Z", "Z*", "E"]

_DEFAULT_NODE_CAP = 5_000
_OUTCOMES = (
    (Fraction(1), Fraction(0), 1, 0),
    (Fraction(0), Fraction(1), 0, 1),
    (Fraction(1, 2), Fraction(1, 2), 0, 0),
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
        self._unplayed = list(self._initial_unplayed)
        self._h2h_vp = [Fraction(0)] * len(self._teams)
        self._h2h_wins = [0] * len(self._teams)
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
        low, high = self._bounds()
        root_mask = self._possible_mask(low, high)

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

        low, high = self._bounds()
        node_mask = self._possible_mask(low, high)
        if game_index == len(self._games) or node_mask.bit_count() == 1:
            self._seed_mask |= node_mask
            return

        if (node_mask & ~self._seed_mask) == 0:
            return

        game = self._games[game_index]
        home = self._index[game.home]
        away = self._index[game.away]
        self._unplayed[home] -= 1
        self._unplayed[away] -= 1
        for home_vp, away_vp, home_win, away_win in _OUTCOMES:
            self._h2h_vp[home] += home_vp
            self._h2h_vp[away] += away_vp
            self._h2h_wins[home] += home_win
            self._h2h_wins[away] += away_win
            self._visit_seed_mask(game_index + 1)
            self._h2h_vp[home] -= home_vp
            self._h2h_vp[away] -= away_vp
            self._h2h_wins[home] -= home_win
            self._h2h_wins[away] -= away_win
            if (node_mask & ~self._seed_mask) == 0:
                break
        self._unplayed[home] += 1
        self._unplayed[away] += 1

    def _visit_clinch(self, game_index: int) -> None:
        self._nodes += 1
        if self._nodes > self._node_cap:
            raise _NodeCapExceeded

        low, high = self._bounds()
        node_mask = self._possible_mask(low, high)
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

        needs_playoff = self._all_playoff and not definite_playoff
        needs_division = self._division_count >= 2 and self._all_division and not division_winner
        needs_bye = self._all_bye and not bye_locked
        needs_top = self._all_top and not top_seed
        needs_possible = not self._possible_playoff and bool(best_possible)
        if not (needs_playoff or needs_division or needs_bye or needs_top or needs_possible):
            return

        game = self._games[game_index]
        home = self._index[game.home]
        away = self._index[game.away]
        self._unplayed[home] -= 1
        self._unplayed[away] -= 1
        for home_vp, away_vp, home_win, away_win in _OUTCOMES:
            self._h2h_vp[home] += home_vp
            self._h2h_vp[away] += away_vp
            self._h2h_wins[home] += home_win
            self._h2h_wins[away] += away_win
            self._visit_clinch(game_index + 1)
            self._h2h_vp[home] -= home_vp
            self._h2h_vp[away] -= away_vp
            self._h2h_wins[home] -= home_win
            self._h2h_wins[away] -= away_win
            still_needed = (
                (self._all_playoff and not definite_playoff)
                or (self._division_count >= 2 and self._all_division and not division_winner)
                or (self._all_bye and not bye_locked)
                or (self._all_top and not top_seed)
                or (not self._possible_playoff and bool(best_possible))
            )
            if not still_needed or self._resolved_unknown():
                break
        self._unplayed[home] += 1
        self._unplayed[away] += 1

    def _resolved_unknown(self) -> bool:
        """Stop once a possible berth and no possible clinch make the result definitely None."""
        division_open = self._division_count >= 2 and self._all_division
        return (
            self._possible_playoff
            and not self._all_top
            and not self._all_playoff
            and not division_open
        )

    def _bounds(self) -> tuple[list[tuple[Fraction, int]], list[tuple[Fraction, int]]]:
        """Return per-team lower and upper (VP, wins) key bounds at this search node."""
        if len(self._teams) == 1:
            rank_minimum = rank_maximum = Fraction(0)
        else:
            rank_minimum, rank_maximum = Fraction(-1), Fraction(2)
        low: list[tuple[Fraction, int]] = []
        high: list[tuple[Fraction, int]] = []
        for index, team in enumerate(self._teams):
            base_vp = team.vp + self._h2h_vp[index]
            base_wins = team.wins + self._h2h_wins[index]
            unplayed = self._unplayed[index]
            low.append((base_vp + rank_minimum * self._remaining_week_count, base_wins))
            high.append(
                (
                    base_vp + rank_maximum * self._remaining_week_count + unplayed,
                    base_wins + unplayed,
                )
            )
        return low, high

    def _possible_mask(
        self,
        low: Sequence[tuple[Fraction, int]],
        high: Sequence[tuple[Fraction, int]],
    ) -> int:
        """Return a 1-indexed bitmask of seeds achievable under independent [low, high] keys."""
        if self._division_count >= 2:
            return self._possible_mask_multi_division(low, high)
        c_low = low[self._candidate]
        c_high = high[self._candidate]
        greater = greater_or_equal = 0
        for index in range(len(self._teams)):
            if index == self._candidate:
                continue
            if low[index] > c_high:
                greater += 1
            if high[index] >= c_low:
                greater_or_equal += 1
        return _range_mask(greater + 1, greater_or_equal + 1)

    def _possible_mask_multi_division(
        self,
        low: Sequence[tuple[Fraction, int]],
        high: Sequence[tuple[Fraction, int]],
    ) -> int:
        """Return achievable seeds with D >= 2 divisions (winners 1..D, wildcards D+1..N)."""
        c_low = low[self._candidate]
        c_high = high[self._candidate]
        other_low_maxes = [max(low[index] for index in group) for group in self._other_div_groups]
        other_high_maxes = [max(high[index] for index in group) for group in self._other_div_groups]

        mask = 0
        own_low_max = max((low[index] for index in self._own_opps), default=None)
        own_high_max = max((high[index] for index in self._own_opps), default=None)

        if own_low_max is None or c_high >= own_low_max:
            c_div_low = c_low if own_low_max is None else max(c_low, own_low_max)
            always_ahead = sum(1 for lo in other_low_maxes if lo > c_high)
            can_beat = sum(1 for hi in other_high_maxes if hi >= c_div_low)
            mask |= _range_mask(1 + always_ahead, 1 + can_beat)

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
            mask |= _range_mask(min_wc, max_wc)

        return mask
