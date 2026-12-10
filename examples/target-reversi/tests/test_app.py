"""Tests for the FastAPI/HTMX layer in ``reversi.app``.

The fragment is parsed with the standard-library ``html.parser`` so the
assertions do not depend on attribute order or quote style.
"""

from __future__ import annotations

import re
import uuid
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient

from reversi.app import app, games
from reversi.game import BLACK, WHITE, Game

SIZE = 8
START_LEGAL = {(2, 4), (3, 5), (4, 2), (5, 3)}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class _TagCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, dict[str, str | None]]] = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_startendtag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


def _tags(html: str) -> list[tuple[str, dict[str, str | None]]]:
    parser = _TagCollector()
    parser.feed(html)
    parser.close()
    return parser.tags


def _root(html: str) -> dict[str, str | None]:
    roots = [attrs for _, attrs in _tags(html) if attrs.get("id") == "game"]
    assert len(roots) == 1, f"expected exactly one #game element, found {len(roots)}"
    return roots[0]


def _cells(html: str) -> list[dict[str, str | None]]:
    cells = [
        attrs
        for tag, attrs in _tags(html)
        if tag == "button" and "data-cell" in attrs
    ]
    return cells


def _cell_map(html: str) -> dict[str, dict[str, str | None]]:
    cells = _cells(html)
    assert len(cells) == SIZE * SIZE, f"expected 64 cells, found {len(cells)}"
    by_cell: dict[str, dict[str, str | None]] = {}
    for attrs in cells:
        key = attrs["data-cell"]
        assert key not in by_cell, f"duplicate data-cell {key}"
        by_cell[key] = attrs
    assert set(by_cell) == {
        f"{row},{col}" for row in range(SIZE) for col in range(SIZE)
    }
    return by_cell


def _classes(attrs: dict[str, str | None]) -> set[str]:
    return set((attrs.get("class") or "").split())


def _create_game(client: TestClient) -> dict[str, str | None]:
    response = client.post("/games")
    assert response.status_code == 200
    return _root(response.text)


def _move(client: TestClient, game_id: str, cell: str | None):
    params = {} if cell is None else {"cell": cell}
    return client.post(f"/games/{game_id}/moves", params=params)


def _filled_board(
    colour: str | None,
    overrides: dict[tuple[int, int], str | None] | None = None,
) -> list[list[str | None]]:
    board = [[colour for _ in range(SIZE)] for _ in range(SIZE)]
    for (row, col), value in (overrides or {}).items():
        board[row][col] = value
    return board


def _pass_position() -> list[list[str | None]]:
    return _filled_board(
        BLACK,
        {
            (0, 0): None,
            (0, 1): WHITE,
            (1, 0): WHITE,
            (1, 1): WHITE,
            (5, 5): BLACK,
            (6, 6): WHITE,
            (6, 7): WHITE,
            (7, 6): WHITE,
            (7, 7): None,
        },
    )


def _board_from_rows(rows: list[str]) -> list[list[str | None]]:
    mapping = {".": None, "B": BLACK, "W": WHITE}
    return [[mapping[char] for char in row] for row in rows]


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clear_game_store():
    games.clear()
    yield
    games.clear()


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


# ---------------------------------------------------------------------------
# GET /
# ---------------------------------------------------------------------------


def test_index_page_contains_title_and_new_game_button(client):
    response = client.get("/")

    assert response.status_code == 200
    assert "Reversi" in response.text
    assert "Neues Spiel" in response.text


def test_index_page_uses_pinned_htmx_and_static_stylesheet(client):
    response = client.get("/")

    assert response.status_code == 200
    assert re.search(r"htmx\.org@\d+\.\d+\.\d+", response.text)
    assert "/static/style.css" in response.text


def test_index_page_renders_a_playable_start_fragment(client):
    response = client.get("/")

    assert response.status_code == 200
    root = _root(response.text)
    assert root["data-game-id"]
    assert root["data-black"] == "2"
    assert root["data-white"] == "2"
    assert root["data-turn"] == "B"
    assert root["data-finished"] == "false"
    assert "Schwarz am Zug" in response.text
    assert len(_cells(response.text)) == 64


def test_static_stylesheet_is_served_with_disc_classes(client):
    response = client.get("/static/style.css")

    assert response.status_code == 200
    assert ".disc-black" in response.text
    assert ".disc-white" in response.text
    assert ".legal" in response.text
    assert ".empty" in response.text


# ---------------------------------------------------------------------------
# POST /games
# ---------------------------------------------------------------------------


def test_post_games_returns_fresh_start_fragment(client):
    response = client.post("/games")

    assert response.status_code == 200
    root = _root(response.text)
    assert root["data-game-id"]
    assert root["data-black"] == "2"
    assert root["data-white"] == "2"
    assert root["data-turn"] == "B"
    assert root["data-finished"] == "false"
    assert "Schwarz am Zug" in response.text
    assert len(_cells(response.text)) == 64


def test_fragment_marks_only_legal_moves_as_active_htmx_buttons(client):
    response = client.post("/games")
    assert response.status_code == 200
    root = _root(response.text)
    game_id = root["data-game-id"]
    cells = _cell_map(response.text)

    for row in range(SIZE):
        for col in range(SIZE):
            attrs = cells[f"{row},{col}"]
            if (row, col) in START_LEGAL:
                assert "disabled" not in attrs
                assert attrs.get("hx-post") == (
                    f"/games/{game_id}/moves?cell={row},{col}"
                )
                assert attrs.get("hx-target") == "#game"
                assert "legal" in _classes(attrs)
                assert "empty" in _classes(attrs)
            else:
                assert "disabled" in attrs

    # Discs carry the visible CSS classes.
    assert "disc-black" in _classes(cells["3,3"])
    assert "disc-black" in _classes(cells["4,4"])
    assert "disc-white" in _classes(cells["4,3"])
    assert "disc-white" in _classes(cells["3,4"])
    # Empty, non-legal cells are marked empty.
    assert "empty" in _classes(cells["0,0"])


def test_fragment_contains_new_game_button_targeting_the_game_container(client):
    response = client.post("/games")

    new_game_buttons = [
        attrs
        for tag, attrs in _tags(response.text)
        if tag == "button" and attrs.get("hx-post") == "/games"
    ]
    assert len(new_game_buttons) == 1
    attrs = new_game_buttons[0]
    assert attrs.get("hx-target") == "#game"
    assert attrs.get("hx-swap") == "outerHTML"
    assert "Neues Spiel" in response.text


# ---------------------------------------------------------------------------
# POST /games/{game_id}/moves
# ---------------------------------------------------------------------------


def test_legal_move_updates_fragment(client):
    root = _create_game(client)
    game_id = root["data-game-id"]

    response = _move(client, game_id, "5,3")

    assert response.status_code == 200
    root = _root(response.text)
    assert root["data-black"] == "4"
    assert root["data-white"] == "1"
    assert root["data-turn"] == "W"
    assert root["data-finished"] == "false"
    assert "Weiß am Zug" in response.text

    errors = [attrs for _, attrs in _tags(response.text) if attrs.get("id") == "error"]
    assert errors == []

    cells = _cell_map(response.text)
    assert "disc-black" in _classes(cells["4,3"])  # d4 was flipped

    # White now has legal moves again; (5,4) is one of them.
    assert "disabled" not in cells["5,4"]
    assert cells["5,4"].get("hx-post") == f"/games/{game_id}/moves?cell=5,4"
    assert cells["5,4"].get("hx-target") == "#game"


def test_illegal_move_shows_error_and_keeps_board(client):
    root = _create_game(client)
    game_id = root["data-game-id"]

    response = _move(client, game_id, "0,0")

    assert response.status_code == 200
    errors = [attrs for _, attrs in _tags(response.text) if attrs.get("id") == "error"]
    assert len(errors) == 1
    assert "Ungültiger Zug" in response.text

    root = _root(response.text)
    assert root["data-black"] == "2"
    assert root["data-white"] == "2"
    assert root["data-turn"] == "B"
    assert root["data-finished"] == "false"
    assert "Schwarz am Zug" in response.text

    cells = _cell_map(response.text)
    assert "disc-black" in _classes(cells["3,3"])
    assert "disc-white" in _classes(cells["4,3"])
    assert "disc-white" in _classes(cells["3,4"])
    assert "empty" in _classes(cells["0,0"])
    assert "legal" in _classes(cells["5,3"])


@pytest.mark.parametrize(
    "cell",
    ["abc", "1,2,3", "-1,0", "8,0", "0,8", "1;2", ""],
)
def test_unreadable_cell_is_rejected_with_error_fragment(client, cell):
    root = _create_game(client)
    game_id = root["data-game-id"]

    response = _move(client, game_id, cell)

    assert response.status_code == 200
    errors = [attrs for _, attrs in _tags(response.text) if attrs.get("id") == "error"]
    assert len(errors) == 1
    assert "Ungültiger Zug" in response.text

    root = _root(response.text)
    assert root["data-black"] == "2"
    assert root["data-white"] == "2"
    assert root["data-turn"] == "B"


def test_missing_cell_parameter_is_rejected_with_error_fragment(client):
    root = _create_game(client)
    game_id = root["data-game-id"]

    response = _move(client, game_id, None)

    assert response.status_code == 200
    errors = [attrs for _, attrs in _tags(response.text) if attrs.get("id") == "error"]
    assert len(errors) == 1
    assert "Ungültiger Zug" in response.text
    assert _root(response.text)["data-black"] == "2"


def test_unknown_game_id_returns_404(client):
    response = _move(client, uuid.uuid4().hex, "5,3")

    assert response.status_code == 404


# ---------------------------------------------------------------------------
# Pass and end-of-game status rendering
# ---------------------------------------------------------------------------


def test_pass_status_is_rendered_and_black_keeps_the_turn(client):
    games["pass-game"] = Game(board=_pass_position(), turn=BLACK)

    response = _move(client, "pass-game", "0,0")

    assert response.status_code == 200
    assert "Weiß hat keine Züge – Schwarz ist erneut am Zug" in response.text

    root = _root(response.text)
    assert root["data-game-id"] == "pass-game"
    assert root["data-black"] == "60"
    assert root["data-white"] == "3"
    assert root["data-turn"] == "B"
    assert root["data-finished"] == "false"

    cells = _cell_map(response.text)
    assert "disabled" not in cells["7,7"]
    assert cells["7,7"].get("hx-post") == "/games/pass-game/moves?cell=7,7"


@pytest.mark.parametrize(
    ("rows", "expected_status", "black", "white"),
    [
        pytest.param(
            ["WWWWWWWW"] * 3 + ["BBBBBBBB"] * 5,
            "Spiel beendet: Schwarz gewinnt 40:24",
            "40",
            "24",
            id="black-wins",
        ),
        pytest.param(
            ["BBBBBBBB"] * 2 + ["BBBBWWWW"] + ["WWWWWWWW"] * 5,
            "Spiel beendet: Weiß gewinnt 20:44",
            "20",
            "44",
            id="white-wins",
        ),
        pytest.param(
            ["BBBBBBBB"] * 4 + ["WWWWWWWW"] * 4,
            "Spiel beendet: Unentschieden 32:32",
            "32",
            "32",
            id="draw",
        ),
    ],
)
def test_finished_game_status_is_rendered(client, rows, expected_status, black, white):
    games["finished-game"] = Game(board=_board_from_rows(rows), turn=BLACK)

    # Any move on a finished board is illegal, but the finished status must
    # still be rendered.
    response = _move(client, "finished-game", "0,0")

    assert response.status_code == 200
    assert expected_status in response.text
    root = _root(response.text)
    assert root["data-black"] == black
    assert root["data-white"] == white
    assert root["data-finished"] == "true"


# ---------------------------------------------------------------------------
# Starting a new game
# ---------------------------------------------------------------------------


def test_new_game_after_a_running_game_returns_a_fresh_start_position(client):
    first = _create_game(client)
    first_id = first["data-game-id"]
    assert _move(client, first_id, "5,3").status_code == 200

    response = client.post("/games")

    assert response.status_code == 200
    second = _root(response.text)
    assert second["data-game-id"] != first_id
    assert second["data-black"] == "2"
    assert second["data-white"] == "2"
    assert second["data-turn"] == "B"
    assert second["data-finished"] == "false"
    assert "Schwarz am Zug" in response.text
    assert len(_cells(response.text)) == 64
