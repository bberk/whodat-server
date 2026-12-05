"""Hand-computed acceptance cases for conservative playoff designations and seed ranges."""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from itertools import product

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.domain.clinch import (
    ClinchMatchup,
    ClinchStatus,
    ClinchTeam,
    PlayoffOutcome,
    compute_clinch_statuses,
    compute_playoff_outcomes,
)
from app.domain.types import TeamWeek
from app.domain.vp_engine import compute_week_vp


def _team(
    team_id: int,
    vp: int,
    wins: int = 0,
    division: str | None = None,
) -> ClinchTeam:
    return ClinchTeam(team_id=team_id, vp=Fraction(vp), wins=wins, division=division)


def _calculate(
    teams: Sequence[ClinchTeam],
    matchups: Sequence[ClinchMatchup] = (),
    *,
    completed_weeks: Sequence[int] = (1,),
    regular_season_length: int = 1,
    playoff_team_count: int | None = 2,
    cup_week: int | None = None,
    bye_count: int | None = None,
    node_cap: int = 5_000,
) -> dict[int, str | None]:
    statuses = compute_clinch_statuses(
        teams,
        matchups,
        completed_weeks=completed_weeks,
        regular_season_length=regular_season_length,
        playoff_team_count=playoff_team_count,
        cup_week=cup_week,
        bye_count=bye_count,
        node_cap=node_cap,
    )
    return dict(statuses)


def _direct_h2h_case(*, cup_week: int | None = None, node_cap: int = 5_000):
    """A/D start on 0, B/C on 6; A plays B and C plays D in the last week."""
    return _calculate(
        [_team(1, 0), _team(2, 6), _team(3, 6), _team(4, 0)],
        [ClinchMatchup(2, 1, 2), ClinchMatchup(2, 3, 4)],
        regular_season_length=2,
        playoff_team_count=2,
        cup_week=cup_week,
        node_cap=node_cap,
    )


def test_AC_PC_01_two_divisions_assign_top_seed_division_berths_and_elimination() -> None:
    """A/D win divisions; B/E take two at-large slots; C/F cannot qualify."""
    teams = [
        _team(1, 20, 8, "East"),
        _team(2, 15, 7, "East"),
        _team(3, 0, 0, "East"),
        _team(4, 10, 5, "West"),
        _team(5, 9, 4, "West"),
        _team(6, 0, 0, "West"),
    ]

    assert _calculate(teams, playoff_team_count=4) == {
        1: "Z",
        2: "X",
        3: "E",
        4: "Y",
        5: "X",
        6: "E",
    }


@pytest.mark.parametrize("division", [None, "Only"])
def test_AC_PC_02_zero_or_one_division_uses_overall_seeding_without_y(
    division: str | None,
) -> None:
    """There is no second auto-berth or Y in a zero/one-division league."""
    teams = [_team(1, 20, division=division), _team(2, 10, division=division)]
    teams.extend([_team(3, 5, division=division), _team(4, 0, division=division)])

    assert _calculate(teams) == {1: "Z", 2: "X", 3: "E", 4: "E"}


def test_AC_PC_03_level_vp_and_wins_at_the_boundary_are_undecided() -> None:
    """PF could break either team's tie, so neither receives a badge or an E."""
    teams = [_team(1, 10, 3), _team(2, 10, 3), _team(3, 0)]

    assert _calculate(teams, playoff_team_count=1) == {1: None, 2: None, 3: "E"}


def test_AC_PC_03_wins_break_a_vp_tie_before_points_for_is_considered() -> None:
    """The VP+wins key is decisive without reading PF when the win totals differ."""
    teams = [_team(1, 10, 4), _team(2, 10, 3)]

    assert _calculate(teams, playoff_team_count=1) == {1: "Z", 2: "E"}


def test_AC_PC_03_tied_division_winner_is_not_a_clinch() -> None:
    """A level VP+wins tie for a division's top spot leaves its winner unresolved."""
    teams = [
        _team(1, 10, 2, "East"),
        _team(2, 10, 2, "East"),
        _team(3, 8, 2, "West"),
        _team(4, 0, 0, "West"),
    ]

    assert _calculate(teams) == {1: None, 2: None, 3: "Y", 4: "E"}


def test_AC_PC_04_exact_late_season_search_respects_direct_h2h_outcomes() -> None:
    """B/C clinch: even a loss leaves them on 5 VP, above A/D's maximum of 3.

    A/D are eliminated because their best decisive win yields 3 VP while the team they beat
    still has 5 and the other 6-VP team has at least 5. The independent root bound is inconclusive
    for B/C, so this also exercises the pruned win/loss/tie search rather than only final tables.
    """
    assert _direct_h2h_case() == {1: "E", 2: "X", 3: "X", 4: "E"}


def test_AC_PC_05_cup_week_counts_rank_vp_but_awards_no_h2h_vp_or_win() -> None:
    """On a cup week C's 4 VP becomes at least 3 and every opponent reaches at most 2.

    On a normal week one opponent can add H2H +1 to +2 and tie C at #1 (blocking Z, while C's
    #1/#2 finish proves X when P=2 because no two others can share the single high-score +1).
    The cup removes that H2H path, so C is a proven top seed.
    """
    teams = [_team(1, 0), _team(2, 0), _team(3, 4), _team(4, 0)]
    matchups = [ClinchMatchup(2, 1, 2), ClinchMatchup(2, 3, 4)]

    normal_p1 = _calculate(teams, matchups, regular_season_length=2, playoff_team_count=1)
    normal_p2 = _calculate(teams, matchups, regular_season_length=2, playoff_team_count=2)
    cup = _calculate(teams, matchups, regular_season_length=2, cup_week=2)

    assert normal_p1[3] is None
    assert normal_p2 == {1: None, 2: None, 3: "X", 4: None}
    assert cup == {1: None, 2: None, 3: "Z", 4: None}


def test_AC_PC_06_byes_keep_rank_vp_extremes_without_h2h_games() -> None:
    """Explicit future byes are valid schedule slots and cannot add a win or H2H VP."""
    teams = [_team(1, 100), _team(2, 50), _team(3, 0)]
    byes = [ClinchMatchup(2, team_id, None) for team_id in (1, 2, 3)]

    assert _calculate(teams, byes, regular_season_length=2, playoff_team_count=1) == {
        1: "Z",
        2: "E",
        3: "E",
    }


def test_AC_PC_07_more_than_four_weeks_remaining_disables_all_designations() -> None:
    """The same runaway standings produce badges at four weeks but none at five."""
    teams = [_team(1, 100), _team(2, 0)]
    future = [ClinchMatchup(week, team_id, None) for week in range(2, 7) for team_id in (1, 2)]

    five_remaining = _calculate(
        teams,
        future,
        regular_season_length=6,
        playoff_team_count=1,
    )
    four_remaining = _calculate(
        teams,
        [matchup for matchup in future if matchup.week >= 3],
        completed_weeks=(1, 2),
        regular_season_length=6,
        playoff_team_count=1,
    )

    assert five_remaining == {1: None, 2: None}
    assert four_remaining == {1: "Z", 2: "E"}


def test_AC_PC_08_missing_playoff_metadata_returns_no_designations() -> None:
    """Existing seasons need a re-sync; the calculator never guesses a playoff field size."""
    teams = [_team(1, 100), _team(2, 0)]

    assert _calculate(teams, playoff_team_count=None) == {1: None, 2: None}


def test_AC_PC_09_node_cap_falls_back_to_unknown_instead_of_a_false_badge() -> None:
    """The cap suppresses B/C's searchable X while retaining independently cheap E proofs."""
    assert _direct_h2h_case(node_cap=1) == {1: "E", 2: None, 3: None, 4: "E"}


def test_clinch_single_team_bye_has_zero_net_rank_component_range() -> None:
    """For N=1, high +1 and low -1 cancel, and the top-half pool is empty."""
    result = _calculate(
        [_team(1, 0)],
        [ClinchMatchup(2, 1, None)],
        regular_season_length=2,
        playoff_team_count=1,
    )

    assert result == {1: "Z"}


def test_clinch_empty_and_duplicate_rosters_do_not_invent_badges() -> None:
    """Empty and non-unique team inputs have no meaningful per-team calculation."""
    assert _calculate(()) == {}
    assert _calculate([_team(1, 1), _team(1, 2)]) == {1: None}


@pytest.mark.parametrize(
    "overrides",
    [
        {"regular_season_length": 0},
        {"regular_season_length": True},
        {"node_cap": 0},
        {"node_cap": True},
        {"playoff_team_count": 0},
        {"playoff_team_count": True},
        {"playoff_team_count": 3},
        {"bye_count": -1},
        {"bye_count": True},
        {"bye_count": 2},
        {"cup_week": 0},
        {"cup_week": 2},
        {"cup_week": True},
        {"completed_weeks": (1, 1)},
        {"completed_weeks": (0,)},
        {"completed_weeks": (2,)},
        {"completed_weeks": (True,)},
    ],
)
def test_clinch_invalid_settings_return_no_designations(
    overrides: dict[str, object],
) -> None:
    """Malformed season settings are unavailable data, not a reason to guess."""
    arguments: dict[str, object] = {
        "teams": [_team(1, 10), _team(2, 0)],
        "playoff_team_count": 1,
    }
    arguments.update(overrides)

    assert _calculate(**arguments) == {1: None, 2: None}  # type: ignore[arg-type]


def test_clinch_negative_wins_return_no_designations() -> None:
    """Invalid current totals cannot support a mathematical proof."""
    assert _calculate([_team(1, 10, -1), _team(2, 0)]) == {1: None, 2: None}


@pytest.mark.parametrize(
    "teams, playoff_team_count",
    [
        (
            [
                _team(1, 10, division="A"),
                _team(2, 8, division="B"),
                _team(3, 0, division="C"),
            ],
            2,
        ),
        ([_team(1, 10, division="A"), _team(2, 0)], 1),
        (
            [_team(1, 10, division="A"), _team(2, 8, division="B"), _team(3, 0)],
            2,
        ),
        ([_team(1, 10, division="A"), _team(2, 0, division="B")], 1),
    ],
)
def test_clinch_unsupported_division_shapes_return_no_designations(
    teams: Sequence[ClinchTeam], playoff_team_count: int
) -> None:
    """Partial divisions or a playoff field smaller than the division count are unsupported."""
    assert _calculate(teams, playoff_team_count=playoff_team_count) == {
        team.team_id: None for team in teams
    }


def test_clinch_rejects_bye_count_above_cap() -> None:
    """Reject explicit bye counts exceeding two (single pool) or the division count."""
    assert (
        compute_playoff_outcomes(
            [_team(1, 20), _team(2, 15), _team(3, 10), _team(4, 0)],
            (),
            completed_weeks=(1,),
            regular_season_length=1,
            playoff_team_count=4,
            cup_week=None,
            bye_count=3,
        )[1].clinch
        is None
    )
    assert (
        compute_playoff_outcomes(
            [
                _team(1, 20, division="A"),
                _team(2, 10, division="A"),
                _team(3, 15, division="B"),
                _team(4, 0, division="B"),
            ],
            (),
            completed_weeks=(1,),
            regular_season_length=1,
            playoff_team_count=4,
            cup_week=None,
            bye_count=3,
        )[1].clinch
        is None
    )


@pytest.mark.parametrize(
    "matchups",
    [
        [ClinchMatchup(1, 1, 2)],
        [ClinchMatchup(2, 99, 2)],
        [ClinchMatchup(2, 1, 99)],
        [ClinchMatchup(2, 1, 1), ClinchMatchup(2, 2, None)],
        [],
        [ClinchMatchup(2, 1, None), ClinchMatchup(2, 1, None)],
    ],
)
def test_clinch_incomplete_or_invalid_future_schedule_returns_no_designations(
    matchups: Sequence[ClinchMatchup],
) -> None:
    """Unknown teams, self games, wrong weeks, and missing/duplicate slots are not schedules."""
    teams = [_team(1, 100), _team(2, 0)]

    assert _calculate(
        teams,
        matchups,
        regular_season_length=2,
        playoff_team_count=1,
    ) == {1: None, 2: None}


def test_clinch_duplicate_participants_with_full_slot_count_are_rejected() -> None:
    """A full-length participant list still must contain every team exactly once."""
    teams = [_team(1, 100), _team(2, 50), _team(3, 0)]
    duplicate = [
        ClinchMatchup(2, 1, None),
        ClinchMatchup(2, 1, None),
        ClinchMatchup(2, 2, None),
    ]

    assert _calculate(
        teams,
        duplicate,
        regular_season_length=2,
        playoff_team_count=1,
    ) == {1: None, 2: None, 3: None}


def _outcomes(
    teams: Sequence[ClinchTeam],
    matchups: Sequence[ClinchMatchup] = (),
    *,
    completed_weeks: Sequence[int] = (1,),
    regular_season_length: int = 2,
    playoff_team_count: int | None = 2,
    cup_week: int | None = None,
    bye_count: int | None = None,
    node_cap: int = 5_000,
) -> dict[int, PlayoffOutcome]:
    return compute_playoff_outcomes(
        teams,
        matchups,
        completed_weeks=completed_weeks,
        regular_season_length=regular_season_length,
        playoff_team_count=playoff_team_count,
        cup_week=cup_week,
        bye_count=bye_count,
        node_cap=node_cap,
    )


def test_seed_range_two_divisions_places_division_winners_before_wildcards() -> None:
    """East #2 cannot pass West winner for seeds 1-2; tied div winners share 1-2."""
    teams = [
        _team(1, 20, 4, "East"),
        _team(2, 16, 4, "East"),
        _team(3, 14, 3, "West"),
        _team(4, 2, 0, "West"),
    ]
    matchups = [
        ClinchMatchup(2, 1, None),
        ClinchMatchup(2, 2, None),
        ClinchMatchup(2, 3, None),
        ClinchMatchup(2, 4, None),
    ]

    outcomes = _outcomes(teams, matchups, regular_season_length=2, playoff_team_count=2)

    assert outcomes[1] == PlayoffOutcome("Z", (1,))
    assert outcomes[2] == PlayoffOutcome("E", (3,))
    assert outcomes[3] == PlayoffOutcome("Y", (2,))
    assert outcomes[4] == PlayoffOutcome("E", (4,))


def test_seed_range_tied_division_winners_both_keep_1_to_2() -> None:
    """Level VP and wins between East and West winners leave seed 1 vs 2 unresolved."""
    teams = [
        _team(1, 20, 4, "East"),
        _team(2, 5, 1, "East"),
        _team(3, 23, 4, "West"),
        _team(4, 5, 1, "West"),
    ]
    matchups = [ClinchMatchup(2, team_id, None) for team_id in (1, 2, 3, 4)]

    outcomes = _outcomes(teams, matchups, regular_season_length=2, playoff_team_count=2)

    # Team 1 best = 22 VP, Team 3 worst = 22 VP (same 4 wins) -> tied division winners.
    assert outcomes[1] == PlayoffOutcome("Y", (1, 2))
    assert outcomes[3] == PlayoffOutcome("Y", (1, 2))
    assert outcomes[2] == PlayoffOutcome("E", (3, 4))
    assert outcomes[4] == PlayoffOutcome("E", (3, 4))


def test_possible_seeds_two_division_gap_keeps_1_and_3_to_4_without_2() -> None:
    """Winning East secures seed 1 over weak West, while losing East drops to wildcards 3-4."""
    # East: team 1 (12, 6w), team 2 (12, 6w), team 3 (11, 6w); West: team 4 (6, 3w), 5 (2, 0w).
    # In week 2 (all byes), team 1 min is 11 and team 4 max is 8, so if team 1 wins East it is
    # always seed 1; if team 2 wins East, team 4 takes seed 2 and team 1 lands in 3-4 -> (1, 3, 4).
    teams = [
        _team(1, 12, 6, "East"),
        _team(2, 12, 6, "East"),
        _team(3, 11, 6, "East"),
        _team(4, 6, 3, "West"),
        _team(5, 2, 0, "West"),
    ]
    matchups = [ClinchMatchup(2, team_id, None) for team_id in (1, 2, 3, 4, 5)]

    outcomes = _outcomes(teams, matchups, regular_season_length=2, playoff_team_count=4)

    assert outcomes[1] == PlayoffOutcome("X", (1, 3, 4))
    assert outcomes[2] == PlayoffOutcome("X", (1, 3, 4))
    assert outcomes[4] == PlayoffOutcome("Y", (2,))
    assert outcomes[5] == PlayoffOutcome("E", (5,))


def test_possible_seeds_keeps_seed_2_when_attainable_between_extremes() -> None:
    """Seed 2 stays possible when intermediate non-H2H scores beat own but trail other."""
    teams = [
        _team(1, 10, 5, "East"),
        _team(2, 10, 5, "East"),
        _team(3, 10, 5, "West"),
        _team(4, 2, 0, "West"),
    ]
    matchups = [ClinchMatchup(2, team_id, None) for team_id in (1, 2, 3, 4)]

    outcomes = _outcomes(teams, matchups, regular_season_length=2, playoff_team_count=2)

    assert outcomes[1] == PlayoffOutcome(None, (1, 2, 3))


def test_possible_seeds_single_team_division_only_assigns_seeds_1_and_2() -> None:
    """A sole member of one division always wins that division (seeds 1-2, never 3)."""
    tied_teams = [
        _team(1, 10, 2, "East"),
        _team(2, 11, 2, "West"),
        _team(3, 4, 0, "West"),
    ]
    matchups = [ClinchMatchup(2, team_id, None) for team_id in (1, 2, 3)]

    tied = _outcomes(tied_teams, matchups, regular_season_length=2, playoff_team_count=2)
    assert tied[1] == PlayoffOutcome("Y", (1, 2))
    assert tied[2] == PlayoffOutcome("Y", (1, 2))
    assert tied[3] == PlayoffOutcome("E", (3,))

    # Team 1 behind West's minimum -> locked at seed 2; Team 1 ahead of West's maximum -> seed 1.
    behind = _outcomes(
        [_team(1, 5, 1, "East"), _team(2, 12, 2, "West"), _team(3, 0, 0, "West")],
        matchups,
        regular_season_length=2,
        playoff_team_count=2,
    )
    assert behind[1] == PlayoffOutcome("Y", (2,))

    ahead = _outcomes(
        [_team(1, 20, 3, "East"), _team(2, 12, 2, "West"), _team(3, 0, 0, "West")],
        matchups,
        regular_season_length=2,
        playoff_team_count=2,
    )
    assert ahead[1] == PlayoffOutcome("Z", (1,))


def test_seed_range_ignores_points_for_when_vp_and_wins_tie() -> None:
    """Tied VP and wins leave both adjacent seeds possible without reading PF."""
    teams = [_team(1, 20, 4), _team(2, 10, 2), _team(3, 10, 2), _team(4, 0, 0)]
    matchups = [ClinchMatchup(2, team_id, None) for team_id in (1, 2, 3, 4)]

    outcomes = _outcomes(teams, matchups, regular_season_length=2, playoff_team_count=2)

    assert outcomes[1] == PlayoffOutcome("Z", (1,))
    assert outcomes[2] == PlayoffOutcome(None, (2, 3))
    assert outcomes[3] == PlayoffOutcome(None, (2, 3))
    assert outcomes[4] == PlayoffOutcome("E", (4,))


def test_seed_range_hides_when_regular_season_is_complete() -> None:
    """Finished regular seasons keep Z/Y/X/E badges while hiding seed ranges."""
    teams = [
        _team(1, 20, 4, "East"),
        _team(2, 5, 1, "East"),
        _team(3, 10, 2, "West"),
        _team(4, 0, 0, "West"),
    ]

    outcomes = _outcomes(
        teams,
        (),
        completed_weeks=(1, 2),
        regular_season_length=2,
        playoff_team_count=2,
    )

    assert {team_id: outcome.clinch for team_id, outcome in outcomes.items()} == {
        1: "Z",
        2: "E",
        3: "Y",
        4: "E",
    }
    assert all(outcome.possible_seeds is None for outcome in outcomes.values())


def test_seed_range_is_hidden_when_every_team_can_still_finish_in_all_spots() -> None:
    """While every team has 1..N possible, possible_seeds is suppressed for everyone."""
    teams = [_team(1, 1, 0), _team(2, 0, 0), _team(3, 0, 0)]
    matchups = [ClinchMatchup(2, 1, 2), ClinchMatchup(2, 3, None)]

    outcomes = _outcomes(teams, matchups, regular_season_length=2, playoff_team_count=2)

    assert all(outcome.possible_seeds is None for outcome in outcomes.values())


def test_seed_range_halfway_gate_and_cheap_bounds_before_final_four_weeks() -> None:
    """Cheap bounds start after halfway; full enumeration waits for the final four weeks."""
    teams = [_team(1, 30, 6), _team(2, 15, 3), _team(3, 15, 3), _team(4, -6, 0)]

    # L=14, completed=7 (exactly halfway): nothing runs yet.
    halfway_matchups = [ClinchMatchup(week, 1, 2) for week in range(8, 15)] + [
        ClinchMatchup(week, 3, 4) for week in range(8, 15)
    ]
    at_halfway = _outcomes(
        teams,
        halfway_matchups,
        completed_weeks=tuple(range(1, 8)),
        regular_season_length=14,
        playoff_team_count=2,
    )
    assert all(outcome == PlayoffOutcome(None, None) for outcome in at_halfway.values())

    # L=14, completed=8 (past halfway, 6 remaining > 4): cheap bounds run (even with node_cap=1),
    # narrowing runaway leader/cellar without running H2H permutations or setting clinch badges.
    past_halfway_matchups = [m for m in halfway_matchups if m.week >= 9]
    past_halfway = _outcomes(
        teams,
        past_halfway_matchups,
        completed_weeks=tuple(range(1, 9)),
        regular_season_length=14,
        playoff_team_count=2,
        node_cap=1,
    )
    assert all(outcome.clinch is None for outcome in past_halfway.values())
    # Team 1 min VP = 30 - 6 = 24; Team 4 max VP = -6 + 6*3 = 12 -> 1 cannot finish 4th, 4 != 1st.
    assert past_halfway[1].possible_seeds == (1, 2, 3)
    assert past_halfway[4].possible_seeds == (2, 3, 4)


def test_seed_range_respects_direct_h2h_and_cup_week() -> None:
    """Direct H2H narrows seed ranges tighter than root bounds; cup week removes H2H swing."""
    # Team 1 (12 VP, 2 wins) vs Team 2 (10 VP, 2 wins); Team 3 (4 VP) vs Team 4 (0 VP).
    # At root: Team 1 worst = 11 VP (2 wins), Team 2 best = 13 VP (3 wins), Team 3 best = 7 VP.
    teams = [_team(1, 12, 2), _team(2, 10, 2), _team(3, 4, 1), _team(4, 0, 0)]
    matchups = [ClinchMatchup(2, 1, 2), ClinchMatchup(2, 3, 4)]

    normal = _outcomes(teams, matchups, regular_season_length=2, playoff_team_count=2)
    cup = _outcomes(teams, matchups, regular_season_length=2, playoff_team_count=2, cup_week=2)

    assert normal[1].possible_seeds == (1, 2)
    assert normal[2].possible_seeds == (1, 2)
    # In a cup week Team 2 can gain at most +2 (12 VP, 2 wins) and Team 1 loses at most -1 (11 VP).
    assert cup[1].possible_seeds == (1, 2)
    assert cup[4].possible_seeds == (4,)


def test_seed_range_node_cap_falls_back_to_root_bounds_while_preserving_clinch() -> None:
    """When seed-range enumeration hits node_cap, root bounds + clinch-only fallback apply."""
    # 6-team, 3-week-remaining schedule (9 games).
    # Candidate 2 (index 1, 13 VP) has seed_nodes=15 while clinch_only returns "X" in 10 nodes.
    # Candidate 3 (index 2, 12 VP, P=2) has seed_nodes=44 while clinch_only returns None in 10.
    # Candidate 5 (index 4, 0 VP, P=2) has seed_nodes=26 while clinch_only returns "E" in 1 node.
    teams = [
        _team(1, 22, 5),
        _team(2, 13, 3),
        _team(3, 12, 3),
        _team(4, 11, 3),
        _team(5, 0, 0),
        _team(6, 0, 0),
    ]
    matchups = [
        ClinchMatchup(4, 1, 2),
        ClinchMatchup(4, 3, 4),
        ClinchMatchup(4, 5, 6),
        ClinchMatchup(5, 1, 3),
        ClinchMatchup(5, 2, 4),
        ClinchMatchup(5, 5, 6),
        ClinchMatchup(6, 1, 4),
        ClinchMatchup(6, 2, 3),
        ClinchMatchup(6, 5, 6),
    ]

    capped_x = _outcomes(
        teams,
        matchups,
        completed_weeks=(1, 2, 3),
        regular_season_length=6,
        playoff_team_count=4,
        node_cap=12,
    )
    assert capped_x[2].clinch == "X"
    assert capped_x[2].possible_seeds == (1, 2, 3, 4)

    capped_e_u = _outcomes(
        teams,
        matchups,
        completed_weeks=(1, 2, 3),
        regular_season_length=6,
        playoff_team_count=2,
        node_cap=15,
    )
    assert capped_e_u[3].clinch is None
    assert capped_e_u[5] == PlayoffOutcome("E", (4, 5, 6))

    # Two-division Y fallback: seed enumeration overflows node_cap=10 while clinch_only proves Y.
    y_teams = [
        _team(1, 13, 3, "East"),
        _team(2, 0, 0, "East"),
        _team(3, 0, 0, "East"),
        _team(4, 21, 5, "West"),
        _team(5, 12, 3, "West"),
        _team(6, 0, 0, "West"),
    ]
    y_matchups = [
        ClinchMatchup(4, 4, 1),
        ClinchMatchup(4, 2, 3),
        ClinchMatchup(4, 5, 6),
        ClinchMatchup(5, 1, 2),
        ClinchMatchup(5, 3, 6),
        ClinchMatchup(5, 4, 5),
        ClinchMatchup(6, 1, 3),
        ClinchMatchup(6, 2, 5),
        ClinchMatchup(6, 4, 6),
    ]
    capped_y = _outcomes(
        y_teams,
        y_matchups,
        completed_weeks=(1, 2, 3),
        regular_season_length=6,
        playoff_team_count=4,
        node_cap=10,
    )
    assert capped_y[1] == PlayoffOutcome("Y", (1, 2))

    # Coupled H2H clinch=X where root bound is inconclusive:
    # teams 2..5 each have 2.5 VP and pair off (2v3, 4v5), so at most one per pair can pass
    # team 1 (6 VP). seed_mask takes 15 nodes while clinch_only finishes all 3 outcomes in 13.
    coupled_teams = [
        ClinchTeam(1, Fraction(6), 2, None),
        ClinchTeam(2, Fraction(5, 2), 0, None),
        ClinchTeam(3, Fraction(5, 2), 0, None),
        ClinchTeam(4, Fraction(5, 2), 0, None),
        ClinchTeam(5, Fraction(5, 2), 0, None),
        ClinchTeam(6, Fraction(8), 2, None),
    ]
    coupled_matchups = [
        ClinchMatchup(2, 6, 1),
        ClinchMatchup(2, 2, 3),
        ClinchMatchup(2, 4, 5),
    ]
    coupled = _outcomes(
        coupled_teams,
        coupled_matchups,
        completed_weeks=(1,),
        regular_season_length=2,
        playoff_team_count=4,
        node_cap=5,
    )
    assert coupled[1] == PlayoffOutcome("X", (1, 2, 3))

    # Tiny node_cap=2 overflows both searches cleanly, returning clinch=None and sound root masks.
    tiny_capped = _outcomes(
        teams,
        matchups,
        completed_weeks=(1, 2, 3),
        regular_season_length=6,
        playoff_team_count=2,
        node_cap=2,
    )
    assert tiny_capped[3] == PlayoffOutcome(None, (1, 2, 3, 4, 5))

    # Bye suffix (*) is preserved when seed enumeration hits node_cap and clinch_only proves Y*.
    capped_y_star = _outcomes(
        y_teams,
        y_matchups,
        completed_weeks=(1, 2, 3),
        regular_season_length=6,
        playoff_team_count=6,
        bye_count=2,
        node_cap=10,
    )
    assert capped_y_star[1] == PlayoffOutcome("Y*", (1, 2))


@dataclass(frozen=True)
class LeagueCase:
    """Declarative config and expected outcomes for reusable multi-division/bye clinch tests."""

    divisions: Sequence[str | None]
    totals: Sequence[tuple[int, int]]
    playoff_team_count: int
    expected: dict[int, tuple[ClinchStatus | None, tuple[int, ...] | None]]
    bye_count: int | None = None
    completed_weeks: Sequence[int] = (1,)
    regular_season_length: int = 2
    cup_week: int | None = None
    matchups: Sequence[ClinchMatchup] | None = None
    node_cap: int = 5_000


def _assert_league_case(case: LeagueCase) -> None:
    teams = [
        _team(index + 1, vp, wins, div)
        for index, (div, (vp, wins)) in enumerate(zip(case.divisions, case.totals, strict=True))
    ]
    completed = frozenset(case.completed_weeks)
    matchups = (
        case.matchups
        if case.matchups is not None
        else [
            ClinchMatchup(week, team.team_id, None)
            for week in range(1, case.regular_season_length + 1)
            if week not in completed
            for team in teams
        ]
    )
    outcomes = compute_playoff_outcomes(
        teams,
        matchups,
        completed_weeks=case.completed_weeks,
        regular_season_length=case.regular_season_length,
        playoff_team_count=case.playoff_team_count,
        cup_week=case.cup_week,
        bye_count=case.bye_count,
        node_cap=case.node_cap,
    )
    actual = {
        team_id: (outcome.clinch, outcome.possible_seeds) for team_id, outcome in outcomes.items()
    }
    assert actual == case.expected


@pytest.mark.parametrize(
    ("label", "case"),
    [
        (
            "1-div-0-byes-inferred-P4",
            LeagueCase(
                divisions=("Only", "Only", "Only", "Only", "Only"),
                totals=((30, 5), (20, 4), (15, 3), (10, 2), (0, 0)),
                playoff_team_count=4,
                expected={
                    1: ("Z", (1,)),
                    2: ("X", (2,)),
                    3: ("X", (3,)),
                    4: ("X", (4,)),
                    5: ("E", (5,)),
                },
            ),
        ),
        (
            "1-div-1-bye-inferred-P7",
            LeagueCase(
                divisions=(None,) * 8,
                totals=(
                    (40, 7),
                    (30, 6),
                    (24, 5),
                    (20, 4),
                    (16, 3),
                    (12, 2),
                    (8, 1),
                    (0, 0),
                ),
                playoff_team_count=7,
                expected={
                    1: ("Z*", (1,)),
                    2: ("X", (2,)),
                    3: ("X", (3,)),
                    7: ("X", (7,)),
                    8: ("E", (8,)),
                }
                | {tid: ("X", (tid,)) for tid in (4, 5, 6)},
            ),
        ),
        (
            "1-div-2-byes-inferred-P6-top-two-get-byes",
            LeagueCase(
                divisions=("Single",) * 7,
                totals=((40, 7), (30, 6), (22, 4), (18, 3), (14, 2), (10, 1), (0, 0)),
                playoff_team_count=6,
                expected={
                    1: ("Z*", (1,)),
                    2: ("X*", (2,)),
                    3: ("X", (3,)),
                    4: ("X", (4,)),
                    5: ("X", (5,)),
                    6: ("X", (6,)),
                    7: ("E", (7,)),
                },
            ),
        ),
        (
            "2-div-0-byes-inferred-P4",
            LeagueCase(
                divisions=("A", "A", "B", "B", "B"),
                totals=((30, 5), (14, 3), (20, 4), (10, 2), (0, 0)),
                playoff_team_count=4,
                expected={
                    1: ("Z", (1,)),
                    2: ("X", (3,)),
                    3: ("Y", (2,)),
                    4: ("X", (4,)),
                    5: ("E", (5,)),
                },
            ),
        ),
        (
            "2-div-1-bye-inferred-P7",
            LeagueCase(
                divisions=("A", "A", "A", "A", "B", "B", "B", "B"),
                totals=(
                    (40, 7),
                    (22, 5),
                    (14, 3),
                    (6, 1),
                    (30, 6),
                    (18, 4),
                    (10, 2),
                    (0, 0),
                ),
                playoff_team_count=7,
                expected={
                    1: ("Z*", (1,)),
                    2: ("X", (3,)),
                    3: ("X", (5,)),
                    4: ("X", (7,)),
                    5: ("Y", (2,)),
                    6: ("X", (4,)),
                    7: ("X", (6,)),
                    8: ("E", (8,)),
                },
            ),
        ),
        (
            "2-div-2-byes-inferred-P6",
            LeagueCase(
                divisions=("A", "A", "A", "B", "B", "B", "B"),
                totals=((40, 7), (22, 5), (10, 2), (30, 6), (18, 4), (14, 3), (0, 0)),
                playoff_team_count=6,
                expected={
                    1: ("Z*", (1,)),
                    2: ("X", (3,)),
                    3: ("X", (6,)),
                    4: ("Y*", (2,)),
                    5: ("X", (4,)),
                    6: ("X", (5,)),
                    7: ("E", (7,)),
                },
            ),
        ),
        (
            "3-div-0-byes-inferred-P4",
            LeagueCase(
                divisions=("Gold", "Gold", "Green", "Green", "Red", "Red"),
                totals=((40, 7), (14, 3), (30, 6), (8, 1), (22, 5), (0, 0)),
                playoff_team_count=4,
                expected={
                    1: ("Z", (1,)),
                    2: ("X", (4,)),
                    3: ("Y", (2,)),
                    4: ("E", (5,)),
                    5: ("Y", (3,)),
                    6: ("E", (6,)),
                },
            ),
        ),
        (
            "3-div-1-bye-inferred-P7",
            LeagueCase(
                divisions=("Gold",) * 3 + ("Green",) * 3 + ("Red",) * 3,
                totals=(
                    (40, 7),
                    (22, 4),
                    (4, 1),
                    (32, 6),
                    (18, 3),
                    (9, 2),
                    (27, 5),
                    (14, 3),
                    (0, 0),
                ),
                playoff_team_count=7,
                expected={
                    1: ("Z*", (1,)),
                    2: ("X", (4,)),
                    3: ("E", (8,)),
                    4: ("Y", (2,)),
                    5: ("X", (5,)),
                    6: ("X", (7,)),
                    7: ("Y", (3,)),
                    8: ("X", (6,)),
                    9: ("E", (9,)),
                },
            ),
        ),
        (
            "3-div-2-byes-inferred-P6-only-top-2-winners-get-star",
            LeagueCase(
                divisions=("Gold", "Gold", "Gold", "Green", "Green", "Green", "Red", "Red"),
                totals=(
                    (40, 7),
                    (20, 4),
                    (6, 1),
                    (32, 6),
                    (16, 3),
                    (10, 2),
                    (26, 5),
                    (0, 0),
                ),
                playoff_team_count=6,
                expected={
                    1: ("Z*", (1,)),
                    2: ("X", (4,)),
                    3: ("E", (7,)),
                    4: ("Y*", (2,)),
                    5: ("X", (5,)),
                    6: ("X", (6,)),
                    7: ("Y", (3,)),
                    8: ("E", (8,)),
                },
            ),
        ),
        (
            "3-div-gap-1-2-and-4-5-skipping-3",
            LeagueCase(
                divisions=("Gold", "Gold", "Green", "Green", "Green", "Red", "Red"),
                totals=((40, 7), (0, 0), (22, 6), (22, 6), (21, 6), (12, 3), (-6, 0)),
                playoff_team_count=6,
                expected={
                    1: ("Z*", (1,)),
                    2: ("X", (6,)),
                    3: ("X", (2, 4, 5)),
                    4: ("X", (2, 4, 5)),
                    5: ("X", (2, 4, 5)),
                    6: ("Y", (3,)),
                    7: ("E", (7,)),
                },
            ),
        ),
        (
            "4-div-0-byes-inferred-P8",
            LeagueCase(
                divisions=("A", "A", "B", "B", "C", "C", "D", "D", "D"),
                totals=(
                    (48, 8),
                    (18, 4),
                    (40, 7),
                    (12, 2),
                    (32, 6),
                    (6, 1),
                    (24, 5),
                    (15, 3),
                    (0, 0),
                ),
                playoff_team_count=8,
                expected={
                    1: ("Z", (1,)),
                    2: ("X", (5,)),
                    3: ("Y", (2,)),
                    4: ("X", (7,)),
                    5: ("Y", (3,)),
                    6: ("X", (8,)),
                    7: ("Y", (4,)),
                    8: ("X", (6,)),
                    9: ("E", (9,)),
                },
            ),
        ),
        (
            "4-div-1-bye-inferred-P7",
            LeagueCase(
                divisions=("A", "A", "B", "B", "C", "C", "D", "D"),
                totals=(
                    (48, 8),
                    (14, 3),
                    (40, 7),
                    (6, 1),
                    (32, 6),
                    (0, 0),
                    (24, 5),
                    (18, 4),
                ),
                playoff_team_count=7,
                expected={
                    1: ("Z*", (1,)),
                    2: ("X", (6,)),
                    3: ("Y", (2,)),
                    4: ("X", (7,)),
                    5: ("Y", (3,)),
                    6: ("E", (8,)),
                    7: ("Y", (4,)),
                    8: ("X", (5,)),
                },
            ),
        ),
        (
            "4-div-2-byes-inferred-P6-and-gap-1-2-5-6",
            LeagueCase(
                divisions=("A", "A", "B", "B", "B", "C", "C", "D", "D"),
                totals=(
                    (50, 9),
                    (6, 1),
                    (28, 7),
                    (28, 7),
                    (27, 7),
                    (18, 4),
                    (-6, 0),
                    (12, 2),
                    (0, 0),
                ),
                playoff_team_count=6,
                expected={
                    1: ("Z*", (1,)),
                    2: ("E", (7,)),
                    3: ("X", (2, 5, 6)),
                    4: ("X", (2, 5, 6)),
                    5: ("X", (2, 5, 6)),
                    6: ("Y", (3,)),
                    7: ("E", (9,)),
                    8: ("Y", (4,)),
                    9: ("E", (8,)),
                },
            ),
        ),
        (
            "4-div-2-byes-P6-both-Y*-and-Y",
            LeagueCase(
                divisions=("A", "A", "B", "B", "C", "C", "D", "D"),
                totals=(
                    (48, 8),
                    (12, 2),
                    (40, 7),
                    (6, 1),
                    (32, 6),
                    (0, 0),
                    (24, 5),
                    (18, 4),
                ),
                playoff_team_count=6,
                expected={
                    1: ("Z*", (1,)),
                    2: ("X", (6,)),
                    3: ("Y*", (2,)),
                    4: ("E", (7,)),
                    5: ("Y", (3,)),
                    6: ("E", (8,)),
                    7: ("Y", (4,)),
                    8: ("X", (5,)),
                },
            ),
        ),
        (
            "explicit-bye-override-P4-with-1-bye",
            LeagueCase(
                divisions=("East", "East", "West", "West"),
                totals=((30, 5), (14, 3), (22, 4), (0, 0)),
                playoff_team_count=4,
                bye_count=1,
                expected={
                    1: ("Z*", (1,)),
                    2: ("X", (3,)),
                    3: ("Y", (2,)),
                    4: ("X", (4,)),
                },
            ),
        ),
    ],
    ids=lambda item: item if isinstance(item, str) else "",
)
def test_playoff_outcomes_divisions_and_byes_matrix(label: str, case: LeagueCase) -> None:
    """Reusable matrix covering 1..4 divisions and 0..2 available byes."""
    del label
    _assert_league_case(case)


def _bits_from_range(lo: int, hi: int) -> int:
    mask = 0
    for seed in range(lo, hi + 1):
        mask |= 1 << (seed - 1)
    return mask


def _oracle_poly_box_feasible(
    lo_desc: Sequence[tuple[Fraction, int]],
    hi_asc: Sequence[tuple[Fraction, int]],
    l_sums: Sequence[Fraction],
    u_sums: Sequence[Fraction],
) -> bool:
    """Return True iff sorted lower/upper bounds meet polymatroid sum bounds."""
    n = len(lo_desc)
    sv, se = Fraction(0), 0
    for k in range(1, n + 1):
        sv += lo_desc[k - 1][0]
        se += lo_desc[k - 1][1]
        if (sv, se) > (u_sums[k], 0):
            return False
    sv, se = Fraction(0), 0
    for k in range(1, n + 1):
        sv += hi_asc[k - 1][0]
        se += hi_asc[k - 1][1]
        if (sv, se) < (l_sums[k], 0):
            return False
    return True


def _oracle_role_feasible(
    cand: int,
    base_vp: Sequence[Fraction],
    wins: Sequence[int],
    d_lo: Sequence[Fraction],
    d_hi: Sequence[Fraction],
    l_sums: Sequence[Fraction],
    u_sums: Sequence[Fraction],
    fixed_roles: dict[int, str],
    extra_los: dict[int, tuple[Fraction, int]],
    extra_his: dict[int, tuple[Fraction, int]],
    pool: Sequence[int],
    k_in_a: int,
) -> bool:
    """Reference solver checking breakpoints and midpoints over t in [d_lo[cand], d_hi[cand]]."""
    n = len(base_vp)
    eff_lo = [max((d_lo[j], 0), extra_los.get(j, (d_lo[j], 0))) for j in range(n)]
    eff_hi = [min((d_hi[j], 0), extra_his.get(j, (d_hi[j], 0))) for j in range(n)]
    if any(lo > hi for lo, hi in zip(eff_lo, eff_hi, strict=True)):
        return False
    t_lo, t_hi = eff_lo[cand][0], eff_hi[cand][0]
    points = {t_lo, t_hi}
    for j in range(n):
        if j != cand:
            diff = base_vp[cand] - base_vp[j]
            for val in (eff_lo[j][0] - diff, eff_hi[j][0] - diff):
                if t_lo < val < t_hi:
                    points.add(val)
    sorted_pts = sorted(points)
    probe_ts = list(sorted_pts)
    for i in range(len(sorted_pts) - 1):
        probe_ts.append((sorted_pts[i] + sorted_pts[i + 1]) / 2)

    for t in probe_ts:
        lo_list: list[tuple[Fraction, int]] = [(t, 0)]
        hi_list: list[tuple[Fraction, int]] = [(t, 0)]
        ok = True
        for j in range(n):
            if j == cand:
                continue
            role = fixed_roles.get(j)
            diff = base_vp[cand] - base_vp[j]
            if role == "A_ge":
                e_a = 0 if wins[j] >= wins[cand] else 1
                lo_j = max(eff_lo[j], (t + diff, e_a))
                if lo_j > eff_hi[j]:
                    ok = False
                    break
                lo_list.append(lo_j)
                hi_list.append(eff_hi[j])
            elif role == "B_le":
                e_b = -1 if wins[j] > wins[cand] else 0
                hi_j = min(eff_hi[j], (t + diff, e_b))
                if eff_lo[j] > hi_j:
                    ok = False
                    break
                lo_list.append(eff_lo[j])
                hi_list.append(hi_j)
            elif j not in pool:
                lo_list.append(eff_lo[j])
                hi_list.append(eff_hi[j])
        if not ok:
            continue

        forced_a = forced_b = 0
        ambig: list[tuple[int, Fraction, int, int]] = []
        for j in pool:
            diff = base_vp[cand] - base_vp[j]
            e_a = 0 if wins[j] >= wins[cand] else 1
            e_b = -1 if wins[j] > wins[cand] else 0
            can_a = (t + diff, e_a) <= eff_hi[j]
            can_b = (t + diff, e_b) >= eff_lo[j]
            if not can_a and not can_b:
                ok = False
                break
            if can_a and not can_b:
                forced_a += 1
                lo_list.append(max(eff_lo[j], (t + diff, e_a)))
                hi_list.append(eff_hi[j])
            elif can_b and not can_a:
                forced_b += 1
                lo_list.append(eff_lo[j])
                hi_list.append(min(eff_hi[j], (t + diff, e_b)))
            else:
                ambig.append((j, diff, e_a, e_b))
        need_a = k_in_a - forced_a
        need_b = (len(pool) - k_in_a) - forced_b
        if not ok or need_a < 0 or need_b < 0:
            continue
        if ambig:
            a_los = sorted(max(eff_lo[j], (t + diff, ea)) for j, diff, ea, _ in ambig)
            b_los = sorted(eff_lo[j] for j, _, _, _ in ambig)
            a_his = sorted((eff_hi[j] for j, _, _, _ in ambig), reverse=True)
            b_his = sorted(
                (min(eff_hi[j], (t + diff, eb)) for j, diff, _, eb in ambig),
                reverse=True,
            )
            lo_list.extend(a_los[:need_a])
            lo_list.extend(b_los[:need_b])
            hi_list.extend(a_his[:need_a])
            hi_list.extend(b_his[:need_b])
        if _oracle_poly_box_feasible(
            sorted(lo_list, reverse=True), sorted(hi_list), l_sums, u_sums
        ):
            return True
    return False


def _brute_force_evaluate_leaf(
    base_vp: Sequence[Fraction],
    wins: Sequence[int],
    d_lo: Sequence[Fraction],
    d_hi: Sequence[Fraction],
    l_sums: Sequence[Fraction],
    u_sums: Sequence[Fraction],
    candidate: int,
    divisions: Sequence[str | None],
) -> int:
    """Reference leaf evaluator enforcing weekly rank-sum polymatroid bounds."""
    n = len(base_vp)
    div_names = sorted({d for d in divisions if d is not None})
    if len(div_names) <= 1:
        pool = [i for i in range(n) if i != candidate]
        mask = 0
        for r in range(n):
            if _oracle_role_feasible(
                candidate, base_vp, wins, d_lo, d_hi, l_sums, u_sums, {}, {}, {}, pool, r
            ):
                mask |= 1 << r
        return mask

    members = {d: [i for i, div in enumerate(divisions) if div == d] for d in div_names}
    cand_div = divisions[candidate]
    assert cand_div is not None
    own_opps = [i for i in members[cand_div] if i != candidate]
    other_divs = [d for d in div_names if d != cand_div]
    low = [(base_vp[i] + d_lo[i], wins[i]) for i in range(n)]
    high = [(base_vp[i] + d_hi[i], wins[i]) for i in range(n)]
    div_max_lo = {d: max(low[i] for i in members[d]) for d in div_names}

    def win_lo(wj: int, d: str) -> tuple[Fraction, int]:
        mvp, mw = div_max_lo[d]
        return (mvp - base_vp[wj], 0 if wins[wj] >= mw else 1)

    def mem_hi(mj: int, wj: int) -> tuple[Fraction, int]:
        return (base_vp[wj] + d_hi[wj] - base_vp[mj], -1 if wins[mj] > wins[wj] else 0)

    mask = 0
    for pat in product((0, 1), repeat=len(other_divs)):
        seed = 1 + sum(pat)
        fixed_base = {j: "B_le" for j in own_opps}
        ahead_opts = []
        valid = True
        for d, flag in zip(other_divs, pat, strict=True):
            if flag == 0:
                for j in members[d]:
                    fixed_base[j] = "B_le"
            else:
                opts = [j for j in members[d] if high[j] >= div_max_lo[d]]
                if not opts:
                    valid = False
                    break
                ahead_opts.append((d, opts))
        if not valid:
            continue
        for picks in product(*(opts for _, opts in ahead_opts)) if ahead_opts else [()]:
            fr = dict(fixed_base)
            extra_los = {candidate: win_lo(candidate, cand_div)}
            for (d, _), p in zip(ahead_opts, picks, strict=True):
                fr[p] = "A_ge"
                extra_los[p] = win_lo(p, d)
            if _oracle_role_feasible(
                candidate, base_vp, wins, d_lo, d_hi, l_sums, u_sums, fr, extra_los, {}, [], 0
            ):
                mask |= 1 << (seed - 1)
                break

    winners = {d: [i for i in members[d] if high[i] >= div_max_lo[d]] for d in div_names}
    for w_own in [i for i in winners[cand_div] if i != candidate and high[i] >= low[candidate]]:
        for pat in product((0, 1), repeat=len(other_divs)):
            div_win_opts: list[list[int]] = []
            valid_wc = True
            for d, flag in zip(other_divs, pat, strict=True):
                if flag == 0 and div_max_lo[d] > high[candidate]:
                    valid_wc = False
                    break
                ws = [i for i in winners[d] if flag == 0 or high[i] >= low[candidate]]
                if not ws:
                    valid_wc = False
                    break
                div_win_opts.append(ws)
            if not valid_wc:
                continue
            for other_ws in product(*div_win_opts):
                fr = {w_own: "A_ge"}
                extra_los = {w_own: win_lo(w_own, cand_div)}
                extra_his = {j: mem_hi(j, w_own) for j in own_opps if j != w_own}
                pool = [j for j in own_opps if j != w_own]
                for d, flag, wd in zip(other_divs, pat, other_ws, strict=True):
                    extra_los[wd] = win_lo(wd, d)
                    if flag == 0:
                        for j in members[d]:
                            fr[j] = "B_le"
                    else:
                        fr[wd] = "A_ge"
                        for j in members[d]:
                            if j != wd:
                                extra_his[j] = mem_hi(j, wd)
                                pool.append(j)
                c_ub_eff = min(high[candidate], high[w_own])
                min_r = sum(1 for j in pool if low[j] > c_ub_eff)
                max_r = sum(1 for j in pool if high[j] >= low[candidate])
                for r in range(min_r, max_r + 1):
                    seed = len(div_names) + 1 + r
                    if (mask >> (seed - 1)) & 1:
                        continue
                    if _oracle_role_feasible(
                        candidate,
                        base_vp,
                        wins,
                        d_lo,
                        d_hi,
                        l_sums,
                        u_sums,
                        fr,
                        extra_los,
                        extra_his,
                        pool,
                        r,
                    ):
                        mask |= 1 << (seed - 1)
    return mask


def _brute_force_oracle(
    teams: Sequence[ClinchTeam],
    matchups: Sequence[ClinchMatchup],
    *,
    completed_weeks: Sequence[int],
    regular_season_length: int,
    playoff_team_count: int,
    cup_week: int | None,
    bye_count: int,
) -> dict[int, PlayoffOutcome]:
    """Unpruned exhaustive oracle enumerating all 3^G H2H leaves."""
    ordered = sorted(teams, key=lambda t: t.team_id)
    remaining_weeks = [w for w in range(1, regular_season_length + 1) if w not in completed_weeks]
    games = [
        (m.home_team_id, m.away_team_id)
        for m in matchups
        if m.week != cup_week and m.away_team_id is not None
    ]
    index = {t.team_id: i for i, t in enumerate(ordered)}
    divisions = [t.division for t in ordered]
    division_count = len({d for d in divisions if d is not None})
    n_teams = len(ordered)
    r_count = len(remaining_weeks)
    cutoff = n_teams // 2
    u_sums = [Fraction(0)] + [
        Fraction(r_count * (1 + min(k, cutoff) - (1 if k == n_teams else 0)))
        for k in range(1, n_teams + 1)
    ]
    total = Fraction(r_count * cutoff)
    l_sums = [total - u_sums[n_teams - k] for k in range(n_teams + 1)]

    seed_masks = [0] * n_teams
    outcomes = (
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
    for combo in product(outcomes, repeat=len(games)):
        h2h_vp = [Fraction(0)] * n_teams
        h2h_wins = [0] * n_teams
        d_s_min = [Fraction(0)] * n_teams
        d_s_max = [Fraction(0)] * n_teams
        decided = [0] * n_teams
        for (home_id, away_id), (hv, av, hw, aw, hlo, hhi, alo, ahi) in zip(
            games, combo, strict=True
        ):
            assert away_id is not None
            hi, ai = index[home_id], index[away_id]
            h2h_vp[hi] += hv
            h2h_vp[ai] += av
            h2h_wins[hi] += hw
            h2h_wins[ai] += aw
            d_s_min[hi] += hlo
            d_s_max[hi] += hhi
            d_s_min[ai] += alo
            d_s_max[ai] += ahi
            decided[hi] += 1
            decided[ai] += 1

        base_vp = [ordered[i].vp + h2h_vp[i] for i in range(n_teams)]
        wins = [ordered[i].wins + h2h_wins[i] for i in range(n_teams)]
        d_lo = [d_s_min[i] - (r_count - decided[i]) for i in range(n_teams)]
        d_hi = [d_s_max[i] + 2 * (r_count - decided[i]) for i in range(n_teams)]
        for cand in range(n_teams):
            seed_masks[cand] |= _brute_force_evaluate_leaf(
                base_vp, wins, d_lo, d_hi, l_sums, u_sums, cand, divisions
            )

    full_mask = (1 << n_teams) - 1
    any_narrowed = any(mask != full_mask for mask in seed_masks)
    result: dict[int, PlayoffOutcome] = {}
    for i, team in enumerate(ordered):
        mask = seed_masks[i]
        lo = (mask & -mask).bit_length()
        hi = mask.bit_length()
        clinch: ClinchStatus | None = None
        if lo > playoff_team_count:
            clinch = "E"
        elif hi == 1:
            clinch = "Z*" if bye_count > 0 else "Z"
        elif division_count >= 2 and hi <= division_count:
            clinch = "Y*" if hi <= bye_count else "Y"
        elif hi <= playoff_team_count:
            clinch = "X*" if hi <= bye_count else "X"
        seeds = tuple(seed for seed in range(1, n_teams + 1) if (mask >> (seed - 1)) & 1)
        result[team.team_id] = PlayoffOutcome(
            clinch=clinch,
            possible_seeds=seeds if any_narrowed else None,
        )
    return result


@given(
    vps=st.lists(st.integers(-2, 16), min_size=6, max_size=6),
    wins=st.lists(st.integers(0, 4), min_size=6, max_size=6),
    division_count=st.sampled_from((1, 2, 3, 4)),
    remaining_weeks=st.integers(1, 2),
    cup_last=st.booleans(),
    playoff_field=st.integers(4, 6),
    byes=st.integers(0, 2),
)
@settings(max_examples=12, deadline=None)
def test_compute_playoff_outcomes_matches_unpruned_oracle(
    vps: list[int],
    wins: list[int],
    division_count: int,
    remaining_weeks: int,
    cup_last: bool,
    playoff_field: int,
    byes: int,
) -> None:
    """Pruned search matches unpruned 3^G enumeration across 1..4 divisions and 0..2 byes."""
    div_layouts: dict[int, tuple[str | None, ...]] = {
        1: ("Only",) * 6,
        2: ("A", "A", "A", "B", "B", "B"),
        3: ("A", "A", "B", "B", "C", "C"),
        4: ("A", "A", "B", "B", "C", "D"),
    }
    divisions = div_layouts[division_count]
    effective_byes = min(byes, division_count if division_count >= 2 else 2, playoff_field)
    teams = [
        ClinchTeam(team_id=i + 1, vp=Fraction(vps[i]), wins=wins[i], division=divisions[i])
        for i in range(6)
    ]
    completed_count = 3
    total_weeks = completed_count + remaining_weeks
    completed = tuple(range(1, completed_count + 1))
    matchups: list[ClinchMatchup] = []
    for week in range(completed_count + 1, total_weeks + 1):
        if week % 2 == 0:
            matchups.extend(
                [
                    ClinchMatchup(week, 1, 2),
                    ClinchMatchup(week, 3, 4),
                    ClinchMatchup(week, 5, 6),
                ]
            )
        else:
            matchups.extend(
                [
                    ClinchMatchup(week, 1, 6),
                    ClinchMatchup(week, 2, None),
                    ClinchMatchup(week, 4, None),
                    ClinchMatchup(week, 3, 5),
                ]
            )

    cup_week = total_weeks if cup_last else None
    actual = compute_playoff_outcomes(
        teams,
        matchups,
        completed_weeks=completed,
        regular_season_length=total_weeks,
        playoff_team_count=playoff_field,
        cup_week=cup_week,
        bye_count=effective_byes,
    )
    expected = _brute_force_oracle(
        teams,
        matchups,
        completed_weeks=completed,
        regular_season_length=total_weeks,
        playoff_team_count=playoff_field,
        cup_week=cup_week,
        bye_count=effective_byes,
    )
    assert actual == expected


def test_possible_seeds_multi_division_matches_explicit_delta_enumeration() -> None:
    """Explicit non-H2H score shifts confirm gap preservation across 2- and 3-division shapes."""
    scenarios = [
        # Two-division 1, 3-4 gap (seed 2 unreachable across every non-H2H shift)
        [
            _team(1, 12, 6, "East"),
            _team(2, 12, 6, "East"),
            _team(3, 11, 6, "East"),
            _team(4, 6, 3, "West"),
        ],
        # Intermediate seed 2 reachable via asymmetric East (-1) vs West (+2) non-H2H shifts
        [
            _team(1, 10, 5, "East"),
            _team(2, 10, 5, "East"),
            _team(3, 10, 5, "West"),
            _team(4, 2, 0, "West"),
        ],
        # Three-division gap (1, 2, 4) skipping 3 when Red winner stays at seed 3
        [
            _team(1, 12, 6, "Gold"),
            _team(2, 12, 6, "Gold"),
            _team(3, 8, 4, "Green"),
            _team(4, 4, 2, "Red"),
        ],
    ]
    deltas = tuple(Fraction(step, 2) for step in range(-2, 5))
    for teams in scenarios:
        matchups = [ClinchMatchup(2, t.team_id, None) for t in teams]
        outcomes = _outcomes(teams, matchups, regular_season_length=2, playoff_team_count=4)
        divisions = [t.division for t in teams]
        div_names = sorted({d for d in divisions if d is not None})
        explicit_masks = [0] * len(teams)
        for combo in product(deltas, repeat=len(teams)):
            keys = [(t.vp + d, t.wins) for t, d in zip(teams, combo, strict=True)]
            winners: dict[str, list[int]] = {}
            for div in div_names:
                members = [i for i, team_div in enumerate(divisions) if team_div == div]
                top_key = max(keys[i] for i in members)
                winners[div] = [i for i in members if keys[i] == top_key]
            for cand in range(len(teams)):
                for winner_combo in product(*(winners[div] for div in div_names)):
                    winner_set = set(winner_combo)
                    if cand in winner_set:
                        other_winners = [w for w in winner_combo if w != cand]
                        ahead = sum(1 for w in other_winners if keys[w] > keys[cand])
                        equal = sum(1 for w in other_winners if keys[w] == keys[cand])
                        explicit_masks[cand] |= _bits_from_range(1 + ahead, 1 + ahead + equal)
                    else:
                        greater = sum(
                            1
                            for i in range(len(teams))
                            if i not in winner_set and i != cand and keys[i] > keys[cand]
                        )
                        equal = sum(
                            1
                            for i in range(len(teams))
                            if i not in winner_set and i != cand and keys[i] == keys[cand]
                        )
                        explicit_masks[cand] |= _bits_from_range(
                            len(div_names) + 1 + greater,
                            len(div_names) + 1 + greater + equal,
                        )
        for idx, team in enumerate(teams):
            expected = tuple(
                seed for seed in range(1, len(teams) + 1) if (explicit_masks[idx] >> (seed - 1)) & 1
            )
            assert outcomes[team.team_id].possible_seeds == expected


def test_playoff_outcomes_prevents_impossible_simultaneous_low_or_high_scores() -> None:
    """Two teams cannot both take -1 low score (or +2 high score) every remaining week."""
    saps_case = LeagueCase(
        divisions=(
            "Green",
            "Red",
            "Red",
            "Green",
            "Gold",
            "Green",
            "Gold",
            "Gold",
            "Green",
            "Red",
            "Gold",
            "Red",
        ),
        totals=(
            (19, 9),
            (18, 7),
            (17, 7),
            (16, 7),
            (16, 7),
            (12, 6),
            (12, 6),
            (9, 5),
            (9, 4),
            (7, 6),
            (5, 4),
            (4, 4),
        ),
        matchups=(
            ClinchMatchup(13, 4, 6),
            ClinchMatchup(13, 1, 9),
            ClinchMatchup(13, 10, 12),
            ClinchMatchup(13, 11, 7),
            ClinchMatchup(13, 8, 5),
            ClinchMatchup(13, 3, 2),
            ClinchMatchup(14, 4, 1),
            ClinchMatchup(14, 2, 12),
            ClinchMatchup(14, 6, 9),
            ClinchMatchup(14, 11, 5),
            ClinchMatchup(14, 7, 8),
            ClinchMatchup(14, 3, 10),
        ),
        completed_weeks=tuple(range(1, 13)),
        regular_season_length=14,
        playoff_team_count=6,
        expected={
            1: ("X", (1, 2, 3, 4, 5, 6)),
            2: (None, (1, 2, 3, 4, 5, 6, 7)),
            3: (None, (1, 2, 3, 4, 5, 6, 7, 8)),
            4: (None, (1, 2, 3, 4, 5, 6, 7, 8)),
            5: (None, (1, 2, 3, 4, 5, 6, 7, 8)),
            6: (None, (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11)),
            7: (None, (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11)),
            8: (None, (3, 5, 6, 7, 8, 9, 10, 11, 12)),
            9: (None, (5, 6, 7, 8, 9, 10, 11, 12)),
            10: (None, (6, 7, 8, 9, 10, 11, 12)),
            11: (None, (6, 7, 8, 9, 10, 11, 12)),
            # Max (10 VP, 6 W); 6th & 7th at (12 VP, 6 W) cannot both absorb -2 score VP.
            12: ("E", (7, 8, 9, 10, 11, 12)),
        },
    )
    _assert_league_case(saps_case)

    # Interior convex minimum (D=4 with mixed byes/matchups; hits 1-3, 5-6 gap for A).
    interior_conflict = LeagueCase(
        divisions=("A", "A", "B", "B", "C", "D"),
        totals=((8, 3), (8, 2), (3, 0), (4, 1), (1, 4), (4, 0)),
        matchups=(
            ClinchMatchup(4, 1, 6),
            ClinchMatchup(4, 2, None),
            ClinchMatchup(4, 4, None),
            ClinchMatchup(4, 3, 5),
            ClinchMatchup(5, 1, 2),
            ClinchMatchup(5, 3, 4),
            ClinchMatchup(5, 5, 6),
        ),
        completed_weeks=(1, 2, 3),
        regular_season_length=5,
        playoff_team_count=4,
        expected={
            1: (None, (1, 2, 3, 5, 6)),
            2: (None, (1, 2, 3, 5, 6)),
            3: (None, (1, 2, 3, 4, 5, 6)),
            4: (None, (1, 2, 3, 4, 5, 6)),
            5: ("Y", (2, 3, 4)),
            6: ("Y", (1, 2, 3, 4)),
        },
    )
    _assert_league_case(interior_conflict)

    # Interior positive-minimum convex conflict (West=0 vs North/South=1 meets positively at t=3/5):
    interior_conflict = LeagueCase(
        divisions=("East", "East", "West", "West", "North", "South"),
        totals=((10, 5), (11, 5), (11, 5), (11, 5), (9, 6), (9, 6)),
        playoff_team_count=4,
        expected={
            1: (None, (1, 2, 3, 4, 5, 6)),
            2: (None, (1, 2, 3, 4, 5, 6)),
            3: (None, (1, 2, 3, 4, 5, 6)),
            4: (None, (1, 2, 3, 4, 5, 6)),
            5: ("Y", (1, 2, 3, 4)),
            6: ("Y", (1, 2, 3, 4)),
        },
    )
    _assert_league_case(interior_conflict)


@given(
    vps=st.lists(st.integers(-2, 14), min_size=6, max_size=6),
    wins=st.lists(st.integers(0, 4), min_size=6, max_size=6),
    division_count=st.sampled_from((1, 2, 3, 4)),
    remaining_weeks=st.integers(1, 2),
    cup_last=st.booleans(),
    score_samples=st.lists(
        st.lists(st.integers(1, 5), min_size=6, max_size=6),
        min_size=2,
        max_size=2,
    ),
)
@settings(max_examples=50)
def test_playoff_outcomes_never_excludes_real_weekly_vp_scores(
    vps: list[int],
    wins: list[int],
    division_count: int,
    remaining_weeks: int,
    cup_last: bool,
    score_samples: list[list[int]],
) -> None:
    """Every seed achievable via real ``compute_week_vp`` scores remains in possible_seeds."""
    div_layouts: dict[int, tuple[str | None, ...]] = {
        1: ("Only",) * 6,
        2: ("A", "A", "A", "B", "B", "B"),
        3: ("A", "A", "B", "B", "C", "C"),
        4: ("A", "A", "B", "B", "C", "D"),
    }
    divisions = div_layouts[division_count]
    teams = [
        ClinchTeam(team_id=i + 1, vp=Fraction(vps[i]), wins=wins[i], division=divisions[i])
        for i in range(6)
    ]
    completed_count = 3
    total_weeks = completed_count + remaining_weeks
    completed = tuple(range(1, completed_count + 1))
    rem_weeks = tuple(range(completed_count + 1, total_weeks + 1))
    matchups = [
        m
        for week in rem_weeks
        for m in (
            ClinchMatchup(week, 1, 2),
            ClinchMatchup(week, 3, 4),
            ClinchMatchup(week, 5, 6),
        )
    ]
    cup_week = total_weeks if cup_last else None
    outcomes = compute_playoff_outcomes(
        teams,
        matchups,
        completed_weeks=completed,
        regular_season_length=total_weeks,
        playoff_team_count=4,
        cup_week=cup_week,
    )

    vp_totals = {team.team_id: team.vp for team in teams}
    win_totals = {team.team_id: team.wins for team in teams}
    for w_idx, week in enumerate(rem_weeks):
        scores = score_samples[w_idx]
        opponents = {1: 2, 2: 1, 3: 4, 4: 3, 5: 6, 6: 5}
        week_vp = compute_week_vp(
            [TeamWeek(i + 1, Decimal(scores[i]), opponents[i + 1]) for i in range(6)],
            h2h=(week != cup_week),
        )
        for i in range(6):
            tid = i + 1
            vp_totals[tid] += week_vp[tid].total
            if week != cup_week and scores[i] > scores[opponents[tid] - 1]:
                win_totals[tid] += 1

    keys = {tid: (vp_totals[tid], win_totals[tid]) for tid in vp_totals}
    div_names = sorted({d for d in divisions if d is not None})
    for tid in range(1, 7):
        allowed = outcomes[tid].possible_seeds or (1, 2, 3, 4, 5, 6)
        if division_count <= 1:
            ahead = sum(1 for o in range(1, 7) if o != tid and keys[o] > keys[tid])
            ties = sum(1 for o in range(1, 7) if o != tid and keys[o] == keys[tid])
            for seed in range(1 + ahead, 1 + ahead + ties + 1):
                assert seed in allowed
        else:
            by_div = {d: [i + 1 for i, dv in enumerate(divisions) if dv == d] for d in div_names}
            top_by_div = {
                d: [m for m in by_div[d] if keys[m] == max(keys[x] for x in by_div[d])]
                for d in div_names
            }
            for w_combo in product(*(top_by_div[d] for d in div_names)):
                w_set = set(w_combo)
                if tid in w_set:
                    ahead = sum(1 for w in w_combo if w != tid and keys[w] > keys[tid])
                    ties = sum(1 for w in w_combo if w != tid and keys[w] == keys[tid])
                    for seed in range(1 + ahead, 1 + ahead + ties + 1):
                        assert seed in allowed
                else:
                    ahead = sum(
                        1
                        for o in range(1, 7)
                        if o != tid and o not in w_set and keys[o] > keys[tid]
                    )
                    ties = sum(
                        1
                        for o in range(1, 7)
                        if o != tid and o not in w_set and keys[o] == keys[tid]
                    )
                    for seed in range(
                        division_count + 1 + ahead, division_count + 1 + ahead + ties + 1
                    ):
                        assert seed in allowed
