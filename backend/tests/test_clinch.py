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
    SeedRange,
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

    assert outcomes[1] == PlayoffOutcome("Z", SeedRange(1, 1))
    assert outcomes[2] == PlayoffOutcome("E", SeedRange(3, 3))
    assert outcomes[3] == PlayoffOutcome("Y", SeedRange(2, 2))
    assert outcomes[4] == PlayoffOutcome("E", SeedRange(4, 4))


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

    # Team 1 best = 22 VP, Team 3 worst = 22 VP (same 4 wins) -> candidate_key == other_top!
    assert outcomes[1] == PlayoffOutcome("Y", SeedRange(1, 2))
    assert outcomes[3] == PlayoffOutcome("Y", SeedRange(1, 2))
    assert outcomes[2] == PlayoffOutcome("E", SeedRange(3, 4))
    assert outcomes[4] == PlayoffOutcome("E", SeedRange(3, 4))


def test_seed_range_ignores_points_for_when_vp_and_wins_tie() -> None:
    """Tied VP and wins leave both adjacent seeds possible without reading PF."""
    teams = [_team(1, 20, 4), _team(2, 10, 2), _team(3, 10, 2), _team(4, 0, 0)]
    matchups = [ClinchMatchup(2, team_id, None) for team_id in (1, 2, 3, 4)]

    outcomes = _outcomes(teams, matchups, regular_season_length=2, playoff_team_count=2)

    assert outcomes[1] == PlayoffOutcome("Z", SeedRange(1, 1))
    assert outcomes[2] == PlayoffOutcome(None, SeedRange(2, 3))
    assert outcomes[3] == PlayoffOutcome(None, SeedRange(2, 3))
    assert outcomes[4] == PlayoffOutcome("E", SeedRange(4, 4))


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
    assert all(outcome.seed_range is None for outcome in outcomes.values())


def test_seed_range_is_hidden_when_every_team_can_still_finish_in_all_spots() -> None:
    """While every team has 1..N possible, seed_range is suppressed for everyone."""
    teams = [_team(1, 1, 0), _team(2, 0, 0), _team(3, 0, 0)]
    matchups = [ClinchMatchup(2, 1, 2), ClinchMatchup(2, 3, None)]

    outcomes = _outcomes(teams, matchups, regular_season_length=2, playoff_team_count=2)

    assert all(outcome.seed_range is None for outcome in outcomes.values())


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
    assert past_halfway[1].seed_range == SeedRange(1, 3)
    assert past_halfway[4].seed_range == SeedRange(2, 4)


def test_seed_range_respects_direct_h2h_and_cup_week() -> None:
    """Direct H2H narrows seed ranges tighter than root bounds; cup week removes H2H swing."""
    # Team 1 (12 VP, 2 wins) vs Team 2 (10 VP, 2 wins); Team 3 (4 VP) vs Team 4 (0 VP).
    # At root: Team 1 worst = 11 VP (2 wins), Team 2 best = 13 VP (3 wins), Team 3 best = 7 VP.
    teams = [_team(1, 12, 2), _team(2, 10, 2), _team(3, 4, 1), _team(4, 0, 0)]
    matchups = [ClinchMatchup(2, 1, 2), ClinchMatchup(2, 3, 4)]

    normal = _outcomes(teams, matchups, regular_season_length=2, playoff_team_count=2)
    cup = _outcomes(teams, matchups, regular_season_length=2, playoff_team_count=2, cup_week=2)

    assert normal[1].seed_range == SeedRange(1, 2)
    assert normal[2].seed_range == SeedRange(1, 2)
    # In a cup week Team 2 can gain at most +2 (12 VP, 2 wins) and Team 1 loses at most -1 (11 VP).
    assert cup[1].seed_range == SeedRange(1, 2)
    assert cup[4].seed_range == SeedRange(4, 4)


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
    assert capped_x[2].seed_range == SeedRange(1, 4)

    capped_e_u = _outcomes(
        teams,
        matchups,
        completed_weeks=(1, 2, 3),
        regular_season_length=6,
        playoff_team_count=2,
        node_cap=15,
    )
    assert capped_e_u[3].clinch is None
    assert capped_e_u[5].clinch == "E"

    # Two-division Y fallback: seed_nodes=11 overflows node_cap=10 while clinch_only proves Y in 10.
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
    assert capped_y[1] == PlayoffOutcome("Y", SeedRange(1, 2))

    # Coupled H2H clinch=X where root bound is inconclusive (worst_max=6 > 4):
    # teams 2..5 each have 2.5 VP and pair off (2v3, 4v5), so at most one per pair can pass
    # team 1 (6 VP). seed_range takes 15 nodes while clinch_only finishes all 3 outcomes in 13.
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
    assert coupled[1] == PlayoffOutcome("X", SeedRange(1, 6))

    # Tiny node_cap=2 overflows both searches cleanly, returning clinch=None and sound root ranges.
    tiny_capped = _outcomes(
        teams,
        matchups,
        completed_weeks=(1, 2, 3),
        regular_season_length=6,
        playoff_team_count=2,
        node_cap=2,
    )
    assert tiny_capped[3] == PlayoffOutcome(None, SeedRange(1, 6))


def _brute_force_evaluate(
    keys: Sequence[tuple[Fraction, int]],
    candidate: int,
    divisions: Sequence[str | None],
    two_divisions: bool,
) -> tuple[int, int]:
    """Reference unpruned evaluator checking every (w1, w2) division-winner pair."""
    if not two_divisions:
        candidate_key = keys[candidate]
        greater = sum(1 for i, k in enumerate(keys) if i != candidate and k > candidate_key)
        equal = sum(1 for i, k in enumerate(keys) if i != candidate and k == candidate_key)
        return greater + 1, greater + equal + 1

    div_names = sorted({d for d in divisions if d is not None})
    winners: dict[str, list[int]] = {}
    for div in div_names:
        members = [i for i, d in enumerate(divisions) if d == div]
        top_key = max(keys[i] for i in members)
        winners[div] = [i for i in members if keys[i] == top_key]

    min_seed = len(keys) + 1
    max_seed = 0
    candidate_key = keys[candidate]
    for w1 in winners[div_names[0]]:
        for w2 in winners[div_names[1]]:
            if candidate in (w1, w2):
                other = w2 if candidate == w1 else w1
                if candidate_key > keys[other]:
                    pair_min, pair_max = 1, 1
                elif candidate_key < keys[other]:
                    pair_min, pair_max = 2, 2
                else:
                    pair_min, pair_max = 1, 2
            else:
                greater = sum(
                    1
                    for i, k in enumerate(keys)
                    if i not in (w1, w2, candidate) and k > candidate_key
                )
                equal = sum(
                    1
                    for i, k in enumerate(keys)
                    if i not in (w1, w2, candidate) and k == candidate_key
                )
                pair_min = 2 + greater + 1
                pair_max = 2 + greater + equal + 1
            min_seed = min(min_seed, pair_min)
            max_seed = max(max_seed, pair_max)
    return min_seed, max_seed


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

    min_seeds = [n_teams + 1] * n_teams
    max_seeds = [0] * n_teams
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

        for cand in range(n_teams):
            worst_keys = [
                (
                    ordered[i].vp
                    + h2h_vp[i]
                    + (Fraction(-1) if i == cand else Fraction(2)) * r_count,
                    ordered[i].wins + h2h_wins[i],
                )
                for i in range(n_teams)
            ]
            best_keys = [
                (
                    ordered[i].vp
                    + h2h_vp[i]
                    + (Fraction(2) if i == cand else Fraction(-1)) * r_count,
                    ordered[i].wins + h2h_wins[i],
                )
                for i in range(n_teams)
            ]
            _, w_max = _brute_force_evaluate(worst_keys, cand, divisions, two_divisions)
            b_min, _ = _brute_force_evaluate(best_keys, cand, divisions, two_divisions)
            min_seeds[cand] = min(min_seeds[cand], b_min)
            max_seeds[cand] = max(max_seeds[cand], w_max)

    any_narrowed = any(min_seeds[i] > 1 or max_seeds[i] < n_teams for i in range(n_teams))
    result: dict[int, PlayoffOutcome] = {}
    for i, team in enumerate(ordered):
        lo, hi = min_seeds[i], max_seeds[i]
        clinch: ClinchStatus | None = None
        if lo > playoff_team_count:
            clinch = "E"
        elif hi == 1:
            clinch = "Z"
        elif two_divisions and hi <= 2:
            clinch = "Y"
        elif hi <= playoff_team_count:
            clinch = "X"
        result[team.team_id] = PlayoffOutcome(
            clinch=clinch,
            seed_range=SeedRange(lo, hi) if any_narrowed else None,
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
