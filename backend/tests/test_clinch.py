"""Hand-computed acceptance cases for conservative playoff designations and seed ranges."""

from collections.abc import Sequence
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
    node_cap: int = 5_000,
) -> dict[int, str | None]:
    return compute_clinch_statuses(
        teams,
        matchups,
        completed_weeks=completed_weeks,
        regular_season_length=regular_season_length,
        playoff_team_count=playoff_team_count,
        cup_week=cup_week,
        node_cap=node_cap,
    )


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

    On a normal week an opponent can add H2H +1 to that +2 and tie C on VP and wins, making the
    top seed undecided. The cup removes that H2H path, so C is a proven top seed.
    """
    teams = [_team(1, 0), _team(2, 0), _team(3, 4), _team(4, 0)]
    matchups = [ClinchMatchup(2, 1, 2), ClinchMatchup(2, 3, 4)]

    normal = _calculate(teams, matchups, regular_season_length=2)
    cup = _calculate(teams, matchups, regular_season_length=2, cup_week=2)

    assert normal[3] is None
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
    """More than two divisions or partial division metadata is not a supported seeding shape."""
    assert _calculate(teams, playoff_team_count=playoff_team_count) == {
        team.team_id: None for team in teams
    }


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
    node_cap: int = 5_000,
) -> dict[int, PlayoffOutcome]:
    return compute_playoff_outcomes(
        teams,
        matchups,
        completed_weeks=completed_weeks,
        regular_season_length=regular_season_length,
        playoff_team_count=playoff_team_count,
        cup_week=cup_week,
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
    assert capped_e_u[5] == PlayoffOutcome("E", (3, 4, 5, 6))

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
        node_cap=14,
    )
    assert coupled[1] == PlayoffOutcome("X", (1, 2, 3, 4))

    # Tiny node_cap=2 overflows both searches cleanly, returning clinch=None and sound root masks.
    tiny_capped = _outcomes(
        teams,
        matchups,
        completed_weeks=(1, 2, 3),
        regular_season_length=6,
        playoff_team_count=2,
        node_cap=2,
    )
    assert tiny_capped[3] == PlayoffOutcome(None, (1, 2, 3, 4, 5, 6))


def _bits_from_range(lo: int, hi: int) -> int:
    mask = 0
    for seed in range(lo, hi + 1):
        mask |= 1 << (seed - 1)
    return mask


def _brute_force_evaluate_leaf(
    low_keys: Sequence[tuple[Fraction, int]],
    high_keys: Sequence[tuple[Fraction, int]],
    candidate: int,
    divisions: Sequence[str | None],
    two_divisions: bool,
) -> int:
    """Reference evaluator over all realizable division-winner pairs and key bounds."""
    if not two_divisions:
        greater = sum(
            1 for i in range(len(low_keys)) if i != candidate and low_keys[i] > high_keys[candidate]
        )
        ge = sum(
            1
            for i in range(len(high_keys))
            if i != candidate and high_keys[i] >= low_keys[candidate]
        )
        return _bits_from_range(greater + 1, ge + 1)

    div_names = sorted({d for d in divisions if d is not None})
    members = {d: [i for i, div in enumerate(divisions) if div == d] for d in div_names}
    min_div = {d: max(low_keys[i] for i in members[d]) for d in div_names}
    winners = {d: [i for i in members[d] if high_keys[i] >= min_div[d]] for d in div_names}

    cand_div = divisions[candidate]
    assert cand_div is not None
    mask = 0
    for w1 in winners[div_names[0]]:
        for w2 in winners[div_names[1]]:
            if candidate in (w1, w2):
                other_div = div_names[1] if cand_div == div_names[0] else div_names[0]
                other_winner = w2 if candidate == w1 else w1
                if high_keys[candidate] >= max(min_div[cand_div], min_div[other_div]):
                    mask |= 1
                if max(low_keys[candidate], min_div[cand_div]) <= min(
                    high_keys[candidate], high_keys[other_winner]
                ):
                    mask |= 2
            else:
                own_winner = w1 if divisions[w1] == cand_div else w2
                other_winner = w2 if own_winner == w1 else w1
                if high_keys[own_winner] < max(low_keys[candidate], min_div[cand_div]):
                    continue
                c_wc_hi = min(high_keys[candidate], high_keys[own_winner])
                others = [i for i in range(len(low_keys)) if i not in (w1, w2, candidate)]
                min_wc = 3 + sum(1 for i in others if low_keys[i] > c_wc_hi)
                max_wc = 3 + sum(
                    1
                    for i in others
                    if min(
                        high_keys[i],
                        high_keys[own_winner if divisions[i] == cand_div else other_winner],
                    )
                    >= low_keys[candidate]
                )
                mask |= _bits_from_range(min_wc, max_wc)
    return mask


def _brute_force_oracle(
    teams: Sequence[ClinchTeam],
    matchups: Sequence[ClinchMatchup],
    *,
    completed_weeks: Sequence[int],
    regular_season_length: int,
    playoff_team_count: int,
    cup_week: int | None,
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
    two_divisions = len({d for d in divisions if d is not None}) == 2
    n_teams = len(ordered)
    r_count = len(remaining_weeks)

    seed_masks = [0] * n_teams
    outcomes = (
        (Fraction(1), Fraction(0), 1, 0),
        (Fraction(0), Fraction(1), 0, 1),
        (Fraction(1, 2), Fraction(1, 2), 0, 0),
    )
    for combo in product(outcomes, repeat=len(games)):
        h2h_vp = [Fraction(0)] * n_teams
        h2h_wins = [0] * n_teams
        for (home_id, away_id), (h_vp, a_vp, h_win, a_win) in zip(games, combo, strict=True):
            assert away_id is not None
            h_idx, a_idx = index[home_id], index[away_id]
            h2h_vp[h_idx] += h_vp
            h2h_vp[a_idx] += a_vp
            h2h_wins[h_idx] += h_win
            h2h_wins[a_idx] += a_win

        low_keys = [
            (
                ordered[i].vp + h2h_vp[i] + Fraction(-1) * r_count,
                ordered[i].wins + h2h_wins[i],
            )
            for i in range(n_teams)
        ]
        high_keys = [
            (
                ordered[i].vp + h2h_vp[i] + Fraction(2) * r_count,
                ordered[i].wins + h2h_wins[i],
            )
            for i in range(n_teams)
        ]
        for cand in range(n_teams):
            seed_masks[cand] |= _brute_force_evaluate_leaf(
                low_keys, high_keys, cand, divisions, two_divisions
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
            clinch = "Z"
        elif two_divisions and hi <= 2:
            clinch = "Y"
        elif hi <= playoff_team_count:
            clinch = "X"
        seeds = tuple(seed for seed in range(1, n_teams + 1) if (mask >> (seed - 1)) & 1)
        result[team.team_id] = PlayoffOutcome(
            clinch=clinch,
            possible_seeds=seeds if any_narrowed else None,
        )
    return result


@given(
    vps=st.lists(st.integers(-2, 16), min_size=4, max_size=4),
    wins=st.lists(st.integers(0, 4), min_size=4, max_size=4),
    two_divisions=st.booleans(),
    remaining_weeks=st.integers(1, 2),
    cup_last=st.booleans(),
    bye_pair=st.booleans(),
    playoff_field=st.integers(2, 4),
)
@settings(max_examples=80)
def test_compute_playoff_outcomes_matches_unpruned_oracle(
    vps: list[int],
    wins: list[int],
    two_divisions: bool,
    remaining_weeks: int,
    cup_last: bool,
    bye_pair: bool,
    playoff_field: int,
) -> None:
    """Pruned search matches unpruned 3^G enumeration on both clinch and seed_range."""
    divisions = ("East", "East", "West", "West") if two_divisions else (None, None, None, None)
    teams = [
        ClinchTeam(team_id=i + 1, vp=Fraction(vps[i]), wins=wins[i], division=divisions[i])
        for i in range(4)
    ]
    completed_count = 3
    total_weeks = completed_count + remaining_weeks
    completed = tuple(range(1, completed_count + 1))
    matchups: list[ClinchMatchup] = []
    for week in range(completed_count + 1, total_weeks + 1):
        if bye_pair and week == total_weeks:
            matchups.extend(
                [
                    ClinchMatchup(week, 1, 3),
                    ClinchMatchup(week, 2, None),
                    ClinchMatchup(week, 4, None),
                ]
            )
        elif week % 2 == 0:
            matchups.extend([ClinchMatchup(week, 1, 2), ClinchMatchup(week, 3, 4)])
        else:
            matchups.extend([ClinchMatchup(week, 1, 4), ClinchMatchup(week, 2, 3)])

    cup_week = total_weeks if cup_last else None
    actual = compute_playoff_outcomes(
        teams,
        matchups,
        completed_weeks=completed,
        regular_season_length=total_weeks,
        playoff_team_count=playoff_field,
        cup_week=cup_week,
    )
    expected = _brute_force_oracle(
        teams,
        matchups,
        completed_weeks=completed,
        regular_season_length=total_weeks,
        playoff_team_count=playoff_field,
        cup_week=cup_week,
    )
    assert actual == expected


def test_possible_seeds_two_divisions_matches_explicit_delta_enumeration() -> None:
    """Explicit non-H2H score shifts confirm gap preservation (1, 3-4) and intermediate seed 2."""
    scenarios = [
        # Non-contiguous 1, 3-4 (seed 2 unreachable across every non-H2H shift)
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
                for w1 in winners[div_names[0]]:
                    for w2 in winners[div_names[1]]:
                        if cand in (w1, w2):
                            other = w2 if cand == w1 else w1
                            if keys[cand] > keys[other]:
                                explicit_masks[cand] |= 1
                            elif keys[cand] < keys[other]:
                                explicit_masks[cand] |= 2
                            else:
                                explicit_masks[cand] |= 0b11
                        else:
                            greater = sum(
                                1
                                for i in range(len(teams))
                                if i not in (w1, w2, cand) and keys[i] > keys[cand]
                            )
                            equal = sum(
                                1
                                for i in range(len(teams))
                                if i not in (w1, w2, cand) and keys[i] == keys[cand]
                            )
                            explicit_masks[cand] |= _bits_from_range(
                                3 + greater, 3 + greater + equal
                            )
        for idx, team in enumerate(teams):
            expected = tuple(
                seed for seed in range(1, len(teams) + 1) if (explicit_masks[idx] >> (seed - 1)) & 1
            )
            assert outcomes[team.team_id].possible_seeds == expected
