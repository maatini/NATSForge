"""Pure Reversi rules.

This module deliberately has no dependencies on FastAPI, Jinja or HTTP.  It
only models the board and the rules of the game.

Board coordinates are ``(row, col)`` with ``0 <= row, col < 8``.  Row ``0`` is
the top row and column ``0`` is the left column, so ``(0, 0)`` is a8 and
``(7, 7)`` is h1.  A cell holds ``"B"`` (black), ``"W"`` (white) or ``None``.
"""

from __future__ import annotations

from typing import List, Optional, Tuple

SIZE = 8

BLACK = "B"
WHITE = "W"

Board = List[List[Optional[str]]]
Cell = Tuple[int, int]

# The eight directions a move can capture in.
DIRECTIONS: Tuple[Cell, ...] = (
    (-1, -1),
    (-1, 0),
    (-1, 1),
    (0, -1),
    (0, 1),
    (1, -1),
    (1, 0),
    (1, 1),
)


def opponent(colour: str) -> str:
    """Return the other colour."""
    return WHITE if colour == BLACK else BLACK


def initial_board() -> Board:
    """Return the standard starting position.

    Black occupies d5 ``(3, 3)`` and e4 ``(4, 4)``; White occupies d4
    ``(4, 3)`` and e5 ``(3, 4)``.
    """
    board: Board = [[None for _ in range(SIZE)] for _ in range(SIZE)]
    board[3][3] = BLACK
    board[4][4] = BLACK
    board[4][3] = WHITE
    board[3][4] = WHITE
    return board


def _copy_board(board: Board) -> Board:
    return [row[:] for row in board]


class Game:
    """A single Reversi game in progress."""

    def __init__(self, board: Optional[Board] = None, turn: str = BLACK) -> None:
        if board is None:
            self.board = initial_board()
        else:
            self.board = _copy_board(board)
        self.turn = turn
        # The colour that had to pass on its most recent turn, if any.
        self.passed_player: Optional[str] = None

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------
    def score(self) -> Tuple[int, int]:
        """Return ``(black_discs, white_discs)``."""
        black = 0
        white = 0
        for row in self.board:
            for cell in row:
                if cell == BLACK:
                    black += 1
                elif cell == WHITE:
                    white += 1
        return black, white

    def winner(self) -> Optional[str]:
        """Return the winning colour, or ``None`` for a draw."""
        black, white = self.score()
        if black > white:
            return BLACK
        if white > black:
            return WHITE
        return None

    @property
    def finished(self) -> bool:
        """True when neither colour has a legal move.

        This covers both a full board and positions where both players are
        blocked.
        """
        return not self._has_move(BLACK) and not self._has_move(WHITE)

    def legal_moves_for(self, colour: str) -> List[Cell]:
        """All legal moves for ``colour`` as ``(row, col)`` tuples."""
        return [
            (row, col)
            for row in range(SIZE)
            for col in range(SIZE)
            if self._is_legal_for(colour, row, col)
        ]

    def legal_moves(self) -> List[Cell]:
        """All legal moves for the player whose turn it is."""
        return self.legal_moves_for(self.turn)

    def is_legal(self, row: int, col: int) -> bool:
        """Whether ``(row, col)`` is a legal move for the current player."""
        return self._is_legal_for(self.turn, row, col)

    # ------------------------------------------------------------------
    # Mutation
    # ------------------------------------------------------------------
    def apply_move(self, row: int, col: int) -> bool:
        """Play ``(row, col)`` for the current player.

        Returns ``True`` when the move was legal and applied.  Illegal moves
        leave the board and turn untouched and return ``False``.
        """
        if self.finished:
            return False
        if not self._is_legal_for(self.turn, row, col):
            return False

        flips = self._flips(self.turn, row, col)
        if not flips:
            return False

        self.board[row][col] = self.turn
        for flip_row, flip_col in flips:
            self.board[flip_row][flip_col] = self.turn

        other = opponent(self.turn)
        if self._has_move(other):
            # Normal turn change.
            self.turn = other
            self.passed_player = None
        elif self._has_move(self.turn):
            # The opponent must pass; the current player moves again.
            self.passed_player = other
        else:
            # Neither player can move: the game is over.
            self.passed_player = None

        return True

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    def _is_legal_for(self, colour: str, row: int, col: int) -> bool:
        if not (0 <= row < SIZE and 0 <= col < SIZE):
            return False
        if self.board[row][col] is not None:
            return False
        return bool(self._flips(colour, row, col))

    def _has_move(self, colour: str) -> bool:
        for row in range(SIZE):
            for col in range(SIZE):
                if self._is_legal_for(colour, row, col):
                    return True
        return False

    def _flips(self, colour: str, row: int, col: int) -> List[Cell]:
        """Return all opponent discs captured by placing ``colour`` at the cell."""
        if not (0 <= row < SIZE and 0 <= col < SIZE):
            return []
        if self.board[row][col] is not None:
            return []

        enemy = opponent(colour)
        captured: List[Cell] = []

        for delta_row, delta_col in DIRECTIONS:
            run: List[Cell] = []
            current_row = row + delta_row
            current_col = col + delta_col
            while (
                0 <= current_row < SIZE
                and 0 <= current_col < SIZE
                and self.board[current_row][current_col] == enemy
            ):
                run.append((current_row, current_col))
                current_row += delta_row
                current_col += delta_col
            if (
                run
                and 0 <= current_row < SIZE
                and 0 <= current_col < SIZE
                and self.board[current_row][current_col] == colour
            ):
                captured.extend(run)

        return captured
