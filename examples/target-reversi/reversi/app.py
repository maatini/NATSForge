"""FastAPI + HTMX layer for Reversi.

Only HTTP and template wiring lives here; all rules are in ``reversi.game``.
Games are kept in memory for the lifetime of the process.
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Tuple
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from reversi.game import BLACK, SIZE, WHITE, Game

BASE_DIR = Path(__file__).resolve().parent

templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

app = FastAPI(title="Reversi")
app.mount(
    "/static",
    StaticFiles(directory=str(BASE_DIR / "static")),
    name="static",
)

# In-memory game store: no persistence by design.
games: Dict[str, Game] = {}


def _new_game() -> Tuple[str, Game]:
    game_id = uuid4().hex
    game = Game()
    games[game_id] = game
    return game_id, game


def _parse_cell(cell: Optional[str]) -> Optional[Tuple[int, int]]:
    """Parse ``"row,col"`` into a board coordinate, or ``None`` if unreadable."""
    if cell is None:
        return None
    parts = cell.split(",")
    if len(parts) != 2:
        return None
    try:
        row = int(parts[0])
        col = int(parts[1])
    except (TypeError, ValueError):
        return None
    if not (0 <= row < SIZE and 0 <= col < SIZE):
        return None
    return row, col


def _colour_name(colour: str) -> str:
    return "Schwarz" if colour == BLACK else "Weiß"


def _status_text(game: Game) -> str:
    """Format the human readable status line for the fragment."""
    if game.finished:
        black, white = game.score()
        if black > white:
            return f"Spiel beendet: Schwarz gewinnt {black}:{white}"
        if white > black:
            return f"Spiel beendet: Weiß gewinnt {black}:{white}"
        return f"Spiel beendet: Unentschieden {black}:{white}"

    if game.passed_player is not None:
        return (
            f"{_colour_name(game.passed_player)} hat keine Züge – "
            f"{_colour_name(game.turn)} ist erneut am Zug"
        )

    return f"{_colour_name(game.turn)} am Zug"


def _build_cells(game: Game) -> List[List[dict]]:
    legal = set(game.legal_moves())
    rows: List[List[dict]] = []
    for row in range(SIZE):
        cells: List[dict] = []
        for col in range(SIZE):
            disc = game.board[row][col]
            is_legal = (row, col) in legal
            classes: List[str] = []
            if disc == BLACK:
                classes.append("disc-black")
            elif disc == WHITE:
                classes.append("disc-white")
            else:
                classes.append("empty")
            if is_legal:
                classes.append("legal")
            cells.append(
                {
                    "key": f"{row},{col}",
                    "classes": " ".join(classes),
                    "legal": is_legal,
                }
            )
        rows.append(cells)
    return rows


def _context(game_id: str, game: Game, error: bool = False) -> dict:
    black, white = game.score()
    return {
        "game_id": game_id,
        "black": black,
        "white": white,
        "turn": game.turn,
        "finished": game.finished,
        "status": _status_text(game),
        "cells": _build_cells(game),
        "error": error,
    }


@app.get("/", response_class=HTMLResponse)
async def index(request: Request) -> HTMLResponse:
    game_id, game = _new_game()
    return templates.TemplateResponse(
        request, "index.html", _context(game_id, game)
    )


@app.post("/games", response_class=HTMLResponse)
async def create_game(request: Request) -> HTMLResponse:
    game_id, game = _new_game()
    return templates.TemplateResponse(
        request, "_game.html", _context(game_id, game)
    )


@app.post("/games/{game_id}/moves", response_class=HTMLResponse)
async def play_move(
    request: Request, game_id: str, cell: Optional[str] = None
) -> HTMLResponse:
    game = games.get(game_id)
    if game is None:
        raise HTTPException(status_code=404, detail="Unbekanntes Spiel")

    coordinates = _parse_cell(cell)
    applied = False
    if coordinates is not None:
        applied = game.apply_move(*coordinates)

    return templates.TemplateResponse(
        request,
        "_game.html",
        _context(game_id, game, error=not applied),
    )
