"""Tests for the pure Reversi rules in ``reversi.game``.

The tests build their own board positions so they are deterministic and do
not depend on FastAPI, templates, randomness or any external service.
"""

from __future__ import annotations

import pytest

from reversi.game import BLACK, WHITE, Game, initial_board, opponent

SIZE = 8


def _filled_board(
    colour: str | None = BLACK,
    overrides: dict[tuple[int, int], str | None] | None = None,
) -> list[list[str | None]]:
    board = [[colour for _ in range(SIZE)] for _ in range(SIZE)]
    for (row, col), value in (overrides or {}).items():
        board[row][col] = value
    return board


def _board_from_rows(rows: list[str]) -> list[list[str | None]]:
    mapping = {".": None, "B": BLACK, "W": WHITE}
    assert len(rows) == SIZE
    board: list[list[str | None]] = []
    for row in rows:
        assert len(row) == SIZE
        board.append([mapping[char] for char in row])
    return board


def _pass_position() -> list[list[str | None]]:
    """A board where Black can play (0,0), after which White is blocked.

    Black is placed across the board.  Playing (0,0) flips the three White
    discs around the corner; the only remaining empty cell is (7,7), which is
    a legal Black move but not a legal White move.  Therefore White has to
    pass while Black keeps the turn.
    """
    return _filled_board(
        BLACK,
        {
            (0, 0): None,  # played by Black in the test
            (0, 1): WHITE,
            (1, 0): WHITE,
            (1, 1): WHITE,
            (5, 5): BLACK,  # anchor that makes (7,7) legal for Black
            (6, 6): WHITE,
            (6, 7): WHITE,
            (7, 6): WHITE,
            (7, 7): None,  # Black's spare legal move, never legal for White
        },
    )


# ---------------------------------------------------------------------------
# Starting position
# ---------------------------------------------------------------------------


def test_initial_setup_has_two_discs_each_and_black_to_move():
    game = Game()

    assert game.turn == BLACK
    assert game.score() == (2, 2)
    assert game.board[3][3] == BLACK  # d5
    assert game.board[4][4] == BLACK  # e4
    assert game.board[4][3] == WHITE  # d4
    assert game.board[3][4] == WHITE  # e5
    assert sum(cell is not None for row in game.board for cell in row) == 4
    assert game.passed_player is None
    assert game.finished is False


def test_initial_board_helper_returns_the_standard_layout():
    expected = _board_from_rows(
        [
            "........",
            "........",
            "........",
            "...BW...",  # row 3: (3,3) Black, (3,4) White
            "...WB...",  # row 4: (4,3) White, (4,4) Black
            "........",
            "........",
            "........",
        ]
    )

    assert initial_board() == expected


def test_opponent_returns_the_other_colour():
    assert opponent(BLACK) == WHITE
    assert opponent(WHITE) == BLACK


# ---------------------------------------------------------------------------
# Legal moves and applying a move
# ---------------------------------------------------------------------------


def test_legal_moves_for_black_at_start_are_exactly_the_four_expected_cells():
    game = Game()
    expected = {(2, 4), (3, 5), (4, 2), (5, 3)}

    assert set(game.legal_moves()) == expected
    assert set(game.legal_moves_for(BLACK)) == expected
    for row, col in expected:
        assert game.is_legal(row, col) is True

    assert game.is_legal(5, 4) is False
    assert game.is_legal(0, 0) is False
    assert game.is_legal(3, 3) is False


def test_move_on_d3_flips_d4_and_hands_the_turn_to_white():
    game = Game()

    assert game.apply_move(5, 3) is True

    assert game.board[5][3] == BLACK
    assert game.board[4][3] == BLACK  # the flipped White disc d4
    assert game.board[3][4] == WHITE
    assert game.score() == (4, 1)
    assert game.turn == WHITE
    assert game.passed_player is None
    assert game.finished is False


@pytest.mark.parametrize("cell", [(3, 3), (0, 0), (7, 7), (2, 2)])
def test_illegal_move_leaves_board_and_turn_untouched(cell):
    game = Game()
    before = [row[:] for row in game.board]

    assert game.apply_move(*cell) is False

    assert game.board == before
    assert game.turn == BLACK
    assert game.score() == (2, 2)
    assert game.passed_player is None


def test_illegal_move_on_occupied_opponent_disc_is_rejected():
    game = Game()
    before = [row[:] for row in game.board]

    assert game.apply_move(4, 3) is False

    assert game.board == before
    assert game.turn == BLACK


# ---------------------------------------------------------------------------
# Passing and finishing
# ---------------------------------------------------------------------------


def test_opponent_without_moves_passes_and_black_stays_on_turn():
    game = Game(board=_pass_position(), turn=BLACK)

    assert game.finished is False
    assert game.apply_move(0, 0) is True

    # The three White discs near the corner were flipped.
    assert game.board[0][1] == BLACK
    assert game.board[1][0] == BLACK
    assert game.board[1][1] == BLACK
    assert game.score() == (60, 3)

    # White has no legal move, so Black plays again.
    assert set(game.legal_moves_for(WHITE)) == set()
    assert game.turn == BLACK
    assert game.passed_player == WHITE
    assert game.finished is False
    assert set(game.legal_moves()) == {(7, 7)}


def test_two_consecutive_passes_end_the_game_on_a_full_board():
    game = Game(board=_pass_position(), turn=BLACK)

    assert game.apply_move(0, 0) is True  # White passes
    assert game.apply_move(7, 7) is True  # board becomes full

    assert game.finished is True
    assert game.score() == (64, 0)
    assert game.winner() == BLACK
    assert set(game.legal_moves()) == set()
    assert game.passed_player is None


def test_game_ends_when_neither_player_has_a_legal_move():
    # Black flips the only White disc; afterwards neither side can move even
    # though the board is far from full.
    board = _filled_board(None, {(0, 1): WHITE, (0, 2): BLACK})
    game = Game(board=board, turn=BLACK)

    assert game.finished is False
    assert game.apply_move(0, 0) is True

    assert game.score() == (3, 0)
    assert set(game.legal_moves_for(BLACK)) == set()
    assert set(game.legal_moves_for(WHITE)) == set()
    assert game.finished is True


def test_full_board_is_finished_and_has_no_legal_moves():
    board = _board_from_rows(
        ["BW" * 4 if row % 2 == 0 else "WB" * 4 for row in range(SIZE)]
    )
    game = Game(board=board, turn=BLACK)

    assert game.finished is True
    assert set(game.legal_moves_for(BLACK)) == set()
    assert set(game.legal_moves_for(WHITE)) == set()
    assert set(game.legal_moves()) == set()


def test_move_is_rejected_once_the_game_is_finished():
    board = _board_from_rows(["BBBBBBBB"] * 4 + ["WWWWWWWW"] * 4)
    game = Game(board=board, turn=BLACK)
    before = [row[:] for row in game.board]

    assert game.finished is True
    assert game.apply_move(0, 0) is False
    assert game.board == before


# ---------------------------------------------------------------------------
# Result calculation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rows", "expected_score", "expected_winner"),
    [
        pytest.param(
            ["WWWWWWWW"] * 3 + ["BBBBBBBB"] * 5,
            (40, 24),
            BLACK,
            id="black-wins",
        ),
        pytest.param(
            ["BBBBBBBB"] * 2 + ["BBBBWWWW"] + ["WWWWWWWW"] * 5,
            (20, 44),
            WHITE,
            id="white-wins",
        ),
        pytest.param(
            ["BBBBBBBB"] * 4 + ["WWWWWWWW"] * 4,
            (32, 32),
            None,
            id="draw",
        ),
    ],
)
def test_result_is_computed_from_the_final_board(rows, expected_score, expected_winner):
    game = Game(board=_board_from_rows(rows), turn=BLACK)

    assert game.finished is True
    assert game.score() == expected_score
    assert game.winner() == expected_winner
