"""Conservative, deterministic playoff clinch and seed-range calculations.

The search enumerates every remaining non-cup head-to-head win/loss/tie outcome in the final four
regular-season weeks. Score-ranking VP components are bounded at their feasible weekly extremes
(minimum -1, maximum +2 for a league with at least two teams). Those bounds relax cross-team score
correlation, which can widen a seed range or withhold a badge, but the candidate-worst and
candidate-best directions ensure that relaxation can never exclude a possible seed or create a
false badge. Points for is deliberately absent: level VP and wins at a decisive boundary leave both
orderings possible.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Literal

type ClinchStatus = Literal["X", "Y", "Z", "E"]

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
class SeedRange:
    """Inclusive range of playoff seeds [min_seed, max_seed] still achievable by a team."""

    min_seed: int
    max_seed: int


@dataclass(frozen=True)
class PlayoffOutcome:
    """Proven playoff designation and conservative possible seed range for one team."""

    clinch: ClinchStatus | None
    seed_range: SeedRange | None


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
    node_cap: int = _DEFAULT_NODE_CAP,
) -> dict[int, ClinchStatus | None]:
    """Return each team's proven playoff designation, or None when it is not proven.

    No calculation is attempted with more than four unfinished regular-season weeks. Every
    unfinished week must contain every team exactly once (including explicit byes), and completed
    weeks must be a duplicate-free subset of the season. Two named divisions receive the top two
    seeds; zero or one division uses ordinary overall seeding. Other division shapes, invalid
    settings, and exhausted node budgets conservatively produce no designation.

    Z means a guaranteed top seed, Y a guaranteed division winner without a guaranteed top seed,
    X any other guaranteed berth, and E no possible berth. Search is deterministic and performs
    no I/O. The node cap is per team; other teams keep any independently proven designations.
    """
    outcomes = compute_playoff_outcomes(
        teams,
        remaining_matchups,
        completed_weeks=completed_weeks,
        regular_season_length=regular_season_length,
        playoff_team_count=playoff_team_count,
        cup_week=cup_week,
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
    node_cap: int = _DEFAULT_NODE_CAP,
) -> dict[int, PlayoffOutcome]:
    """Compute proven clinch designations and possible seed ranges for every team.

    Seed ranges use the league's playoff seeding order (division winners first in a two-division
    league, then remaining teams by VP and wins without points for). Cheap root bounds run once
    past the regular season's halfway point (or in the final four weeks for short seasons), full H2H
    enumeration runs only with four or fewer weeks left, and seed ranges are withheld once the
    regular season is complete or while every team can still finish in every spot (1..N).
    """
    result: dict[int, PlayoffOutcome] = {
        team.team_id: PlayoffOutcome(clinch=None, seed_range=None) for team in teams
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
    compute_seed_range = (0 < remaining_count <= 4) or (remaining_count > 4 and past_halfway)
    if not compute_clinch and not compute_seed_range:
        return result
    if cup_week is not None and (not _positive_int(cup_week) or cup_week > regular_season_length):
        return result

    division_names = frozenset(team.division for team in teams if team.division is not None)
    all_divisions = frozenset(team.division for team in teams)
    if len(division_names) > 2 or (len(division_names) == 1 and len(all_divisions) != 1):
        return result
    two_divisions = len(division_names) == 2
    if (two_divisions and (None in all_divisions or playoff_team_count < 2)) or (
        not two_divisions and len(all_divisions) != 1
    ):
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
    seed_ranges: dict[int, SeedRange] = {}
    for candidate in range(len(ordered_teams)):
        team_id = ordered_teams[candidate].team_id
        search = _CandidateSearch(
            ordered_teams,
            games,
            candidate=candidate,
            remaining_week_count=remaining_count,
            playoff_team_count=playoff_team_count,
            two_divisions=two_divisions,
            node_cap=node_cap,
        )
        clinch, seed_range = search.run(
            compute_seed_range=compute_seed_range,
            allow_enumeration=remaining_count <= 4,
        )
        clinches[team_id] = clinch
        if seed_range is not None:
            seed_ranges[team_id] = seed_range

    team_count = len(ordered_teams)
    show_seed_ranges = compute_seed_range and any(
        seed_range.min_seed > 1 or seed_range.max_seed < team_count
        for seed_range in seed_ranges.values()
    )
    return {
        team.team_id: PlayoffOutcome(
            clinch=clinches[team.team_id],
            seed_range=seed_ranges[team.team_id] if show_seed_ranges else None,
        )
        for team in teams
    }


def _positive_int(value: object) -> bool:
    """Reject booleans and non-positive values where a positive integer is required."""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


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
        two_divisions: bool,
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
        self._two_divisions = two_divisions
        self._node_cap = node_cap
        self._index = {team.team_id: index for index, team in enumerate(teams)}
        candidate_div = teams[candidate].division
        self._own_div = tuple(
            index for index, team in enumerate(teams) if team.division == candidate_div
        )
        self._other_div = tuple(
            index for index, team in enumerate(teams) if team.division != candidate_div
        )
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
        self._min_seed = len(self._teams) + 1
        self._max_seed = 0
        self._possible_playoff = False
        self._all_playoff = True
        self._all_division = True
        self._all_top = True

    def run(
        self,
        *,
        compute_seed_range: bool,
        allow_enumeration: bool,
    ) -> tuple[ClinchStatus | None, SeedRange | None]:
        """Compute clinch status and/or possible seed range within the configured bounds."""
        _, root_worst_max = self._evaluate(self._keys(candidate_worst=True))
        root_best_min, _ = self._evaluate(self._keys(candidate_worst=False))
        root_range = SeedRange(min_seed=root_best_min, max_seed=root_worst_max)

        if not allow_enumeration:
            return None, root_range

        if not compute_seed_range:
            # Finished regular season (remaining_week_count == 0): root bounds are exact.
            return self._clinch_from_seed_range(root_best_min, root_worst_max), None

        try:
            self._visit_seed_range(0)
        except _NodeCapExceeded:
            clinch = self._run_clinch_only()
            return clinch, root_range

        seed_range = SeedRange(min_seed=self._min_seed, max_seed=self._max_seed)
        clinch = self._clinch_from_seed_range(self._min_seed, self._max_seed)
        return clinch, seed_range

    def _clinch_from_seed_range(self, min_seed: int, max_seed: int) -> ClinchStatus | None:
        """Map exact conservative [min_seed, max_seed] bounds to Z/Y/X/E."""
        if min_seed > self._playoff_team_count:
            return "E"
        if max_seed == 1:
            return "Z"
        if self._two_divisions and max_seed <= 2:
            return "Y"
        if max_seed <= self._playoff_team_count:
            return "X"
        return None

    def _run_clinch_only(self) -> ClinchStatus | None:
        """Fallback early-exit clinch search when full seed-range enumeration hits node_cap."""
        self._reset_search_state()
        try:
            self._visit_clinch(0)
        except _NodeCapExceeded:
            return None
        if not self._possible_playoff:
            return "E"
        if self._all_top:  # pragma: no cover - AC-PC-09: Z proves in <= seed_range nodes
            return "Z"
        if self._two_divisions and self._all_division:
            return "Y"
        if self._all_playoff:
            return "X"
        return None

    def _visit_seed_range(self, game_index: int) -> None:
        self._nodes += 1
        if self._nodes > self._node_cap:
            raise _NodeCapExceeded

        worst_min, worst_max = self._evaluate(self._keys(candidate_worst=True))
        best_min, best_max = self._evaluate(self._keys(candidate_worst=False))
        if worst_min < self._min_seed:
            self._min_seed = worst_min
        if best_max > self._max_seed:
            self._max_seed = best_max

        if game_index == len(self._games):
            if best_min < self._min_seed:
                self._min_seed = best_min
            if worst_max > self._max_seed:
                self._max_seed = worst_max
            return

        if best_min >= self._min_seed and worst_max <= self._max_seed:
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
            self._visit_seed_range(game_index + 1)
            self._h2h_vp[home] -= home_vp
            self._h2h_vp[away] -= away_vp
            self._h2h_wins[home] -= home_win
            self._h2h_wins[away] -= away_win
            if best_min >= self._min_seed and worst_max <= self._max_seed:
                break
        self._unplayed[home] += 1
        self._unplayed[away] += 1

    def _visit_clinch(self, game_index: int) -> None:
        self._nodes += 1
        if self._nodes > self._node_cap:
            raise _NodeCapExceeded

        _, worst_max = self._evaluate(self._keys(candidate_worst=True))
        definite_playoff = worst_max <= self._playoff_team_count
        division_winner = worst_max <= 2
        top_seed = worst_max == 1
        if definite_playoff:
            self._possible_playoff = True

        best_possible: bool | None = None
        if not self._possible_playoff:
            best_min, _ = self._evaluate(self._keys(candidate_worst=False))
            best_possible = best_min <= self._playoff_team_count
            if not best_possible:
                self._all_playoff = False
                self._all_division = False
                self._all_top = False

        if game_index == len(self._games):
            self._all_playoff = self._all_playoff and definite_playoff
            self._all_division = self._all_division and division_winner
            self._all_top = self._all_top and top_seed
            if best_possible is not None:
                self._possible_playoff = best_possible
            return

        needs_playoff = self._all_playoff and not definite_playoff
        needs_division = self._two_divisions and self._all_division and not division_winner
        needs_top = self._all_top and not top_seed
        needs_possible = not self._possible_playoff and bool(best_possible)
        if not (needs_playoff or needs_division or needs_top or needs_possible):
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
                or (self._two_divisions and self._all_division and not division_winner)
                or (self._all_top and not top_seed)
                or (not self._possible_playoff and bool(best_possible))
            )
            if not still_needed or self._resolved_unknown():
                break
        self._unplayed[home] += 1
        self._unplayed[away] += 1

    def _resolved_unknown(self) -> bool:
        """Stop once a possible berth and no possible clinch make the result definitely None."""
        division_open = self._two_divisions and self._all_division
        return (
            self._possible_playoff
            and not self._all_top
            and not self._all_playoff
            and not division_open
        )

    def _keys(self, *, candidate_worst: bool) -> list[tuple[Fraction, int]]:
        """Build candidate-worst or candidate-best final VP/wins bounds at this search node."""
        if len(self._teams) == 1:
            rank_minimum = rank_maximum = Fraction(0)
        else:
            rank_minimum, rank_maximum = Fraction(-1), Fraction(2)
        keys: list[tuple[Fraction, int]] = []
        for index, team in enumerate(self._teams):
            is_candidate = index == self._candidate
            favorable = is_candidate != candidate_worst
            rank_value = rank_maximum if favorable else rank_minimum
            unplayed = self._unplayed[index] if favorable else 0
            keys.append(
                (
                    team.vp
                    + self._h2h_vp[index]
                    + rank_value * self._remaining_week_count
                    + unplayed,
                    team.wins + self._h2h_wins[index] + unplayed,
                )
            )
        return keys

    def _evaluate(self, keys: Sequence[tuple[Fraction, int]]) -> tuple[int, int]:
        """Return (min_seed, max_seed) for the candidate across all VP/wins tie resolutions."""
        if self._two_divisions:
            return self._evaluate_two_divisions(keys)
        candidate_key = keys[self._candidate]
        greater = equal = 0
        for index, key in enumerate(keys):
            if index == self._candidate:
                continue
            if key > candidate_key:
                greater += 1
            elif key == candidate_key:
                equal += 1
        return greater + 1, greater + equal + 1

    def _evaluate_two_divisions(self, keys: Sequence[tuple[Fraction, int]]) -> tuple[int, int]:
        """Return (min_seed, max_seed) seeding two division winners 1-2 ahead of the rest."""
        own_top = max(keys[index] for index in self._own_div)
        own_top_count = sum(1 for index in self._own_div if keys[index] == own_top)
        other_top = max(keys[index] for index in self._other_div)

        candidate_key = keys[self._candidate]
        total_greater = total_equal = 0
        for index, key in enumerate(keys):
            if index == self._candidate:
                continue
            if key > candidate_key:
                total_greater += 1
            elif key == candidate_key:
                total_equal += 1

        min_seed = len(keys) + 1
        max_seed = 0

        can_win_own = candidate_key == own_top
        if can_win_own:
            if candidate_key > other_top:
                min_seed = 1
                max_seed = 1
            elif candidate_key < other_top:
                min_seed = 2
                max_seed = 2
            else:
                min_seed = 1
                max_seed = 2

        other_can_win_own = (not can_win_own) or (own_top_count > 1)
        if other_can_win_own:
            greater = total_greater
            equal = total_equal
            for winner_key in (own_top, other_top):
                if winner_key > candidate_key:
                    greater -= 1
                elif winner_key == candidate_key:
                    equal -= 1
            min_seed = min(min_seed, 2 + greater + 1)
            max_seed = max(max_seed, 2 + greater + equal + 1)

        return min_seed, max_seed
