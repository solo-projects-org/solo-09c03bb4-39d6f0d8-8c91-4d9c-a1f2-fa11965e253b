"""Focused tests for windowed (paged) transition matrices on the township page."""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import services  # noqa: E402

N = 25  # 25 A classes × 25 B classes -> two pages per axis at 20/page


def a(i):
    return f"a{i:02d}"


def b(i):
    return f"b{i:02d}"


def mapping_text():
    lines = []
    for index in range(1, N + 1):
        lines.append(f"A,{a(index)},A{index:02d}")
        lines.append(f"B,{b(index)},B{index:02d}")
    return "\n".join(lines) + "\n"


def grid_text(rows):
    return ("\n".join(",".join(row) for row in rows) + "\n").encode("utf-8")


def big_grids():
    """Expected whole-table matrix:

    rows 1 and 3 (A grid) are diagonal; row 2 is all a01.  B row 3 is all b01.
    So (Ai, Bi) = 2 for i >= 2, (A01, B01) = 3, (A01, Bi) = 1 for i >= 2.
    Grand total = 75; every A01 row total = 27; all other row totals = 2.
    """
    diagonal_a = [a(i) for i in range(1, N + 1)]
    rows_a = [diagonal_a, [a(1)] * N, diagonal_a]
    rows_b = [
        [b(i) for i in range(1, N + 1)],
        [b(i) for i in range(1, N + 1)],
        [b(1)] * N,
    ]
    return grid_text(rows_a), grid_text(rows_b)


def townships(app):
    with app.app_context():
        return {t["name"]: t["id"] for t in services.list_townships()["townships"]}


def load_big(app, township="多类乡"):
    with app.app_context():
        services.apply_mapping(mapping_text())
        data_a, data_b = big_grids()
        services.apply_sheet(township, "S1", data_a, data_b, 100_000)
    return townships(app)[township]


def matrix_cells(html):
    """Return ({class_a: [cells..., row_total]}, column_totals, grand)."""
    body = re.search(r'<table class="matrix">(.*?)</table>', html, re.S)
    assert body, "matrix table missing"
    rows = {}
    totals = None
    grand = None
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", body.group(1), re.S):
        head = re.search(r"<th>(.*?)</th>", tr, re.S)
        if not head:
            continue
        label = re.sub(r"<[^>]*>", " ", head.group(1)).strip()
        cells = [
            int(re.sub(r"<[^>]*>", " ", cell).split()[0])
            for cell in re.findall(r"<td>(.*?)</td>", tr, re.S)
        ]
        if not cells:
            continue  # header row
        if label == "列合计":
            totals = cells[:-1]
            grand = cells[-1]
        else:
            rows[label] = cells
    assert totals is not None and grand is not None
    return rows, totals, grand


def page(client, tid, token=None, page_a=1, page_b=1):
    url = f"/townships/{tid}?page_a={page_a}&page_b={page_b}"
    if token:
        url += f"&token={token}"
    return client.get(url)


def token_of(html):
    match = re.search(r"token=([A-Za-z0-9_-]+)", html)
    assert match, "snapshot token missing from page"
    return match.group(1)


def matrix_version(response):
    match = re.search(
        r'<strong id="version">(\d+)</strong>', response.get_data(as_text=True)
    )
    assert match
    return int(match.group(1))


def test_window_expands_only_current_cells_but_totals_stay_whole_table(loaded, client):
    tid = load_big(loaded)
    first = page(client, tid)
    assert first.status_code == 200
    html = first.get_data(as_text=True)
    token = token_of(html)
    rows, totals, grand = matrix_cells(html)

    # Page 1 of each axis: classes 1..20, in original sorted order.
    assert list(rows) == [f"A{i:02d}" for i in range(1, 21)]
    assert len(rows["A01"]) == 21  # 20 window cells + row total
    assert "A21" not in rows

    # Window cells only; off-diagonal zeros are explicit.
    assert rows["A01"][0] == 3
    assert rows["A01"][1:20] == [1] * 19
    assert rows["A02"][:20] == [1, 1] + [0] * 18
    assert rows["A03"][:20] == [1, 0, 1] + [0] * 17

    # Row total, column totals and grand total are whole-table values.
    assert rows["A01"][-1] == 27
    assert rows["A02"][-1] == 2
    assert totals[0] == 27
    assert totals[1] == 2
    assert grand == 75
    assert grand == sum(row[-1] for row in rows.values()) + 2 * (
        N - 20
    )  # rows 21..25 still contribute 2 each

    # Page 2 of each axis: classes 21..25.
    second = page(client, tid, token, page_a=2, page_b=2)
    assert second.status_code == 200
    rows2, _, grand2 = matrix_cells(second.get_data(as_text=True))
    assert list(rows2) == [f"A{i:02d}" for i in range(21, 26)]
    assert len(rows2["A21"]) == 6
    assert rows2["A21"][:5] == [1, 0, 0, 0, 0]
    assert rows2["A21"][-1] == 2
    assert grand2 == 75


def test_cross_page_cells_and_totals_reconcile(loaded, client):
    tid = load_big(loaded)
    token = token_of(page(client, tid).get_data(as_text=True))

    whole_row_totals = {}
    window_sum = 0
    col_window_sums = [0, 0]
    for row_page in (1, 2):
        for col_page in (1, 2):
            response = page(client, tid, token, row_page, col_page)
            assert response.status_code == 200
            rows, totals, grand = matrix_cells(response.get_data(as_text=True))
            for label, cells in rows.items():
                window_sum += sum(cells[:-1])
                whole_row_totals[label] = cells[-1]
            for index, value in enumerate(totals):
                if row_page == 1:  # each page shows whole-table column totals
                    col_window_sums[col_page - 1] += value
            assert grand == 75

    # Summing every window cell equals the whole-table grand total.
    assert window_sum == 75
    # Each row's whole-table total equals the sum of its window cells across pages.
    for label, total in whole_row_totals.items():
        assert total == (27 if label == "A01" else 2)
    # Column totals displayed per page are whole-table values: page 1 covers
    # B01..B20 (27 + 19*2), page 2 covers B21..B25 (5*2).
    assert col_window_sums == [65, 10]


def test_details_are_limited_to_current_window(loaded, client):
    tid = load_big(loaded)
    token = token_of(page(client, tid).get_data(as_text=True))

    def details_of(html):
        block = re.search(
            r"<h3>逐对明细（当前窗口）</h3>(.*?)</section>", html, re.S
        ).group(1)
        return re.findall(r"<tr><td>(A\d+)</td><td>(B\d+)</td>", block)

    first_pairs = details_of(page(client, tid, token).get_data(as_text=True))
    assert first_pairs
    assert all(int(x[1:]) <= 20 and int(y[1:]) <= 20 for x, y in first_pairs)
    assert ("A02", "B02") in first_pairs

    last_pairs = details_of(
        page(client, tid, token, page_a=2, page_b=2).get_data(as_text=True)
    )
    assert last_pairs
    assert all(int(x[1:]) > 20 and int(y[1:]) > 20 for x, y in last_pairs)
    assert ("A21", "B21") in last_pairs
    assert ("A01", "B02") not in last_pairs


def test_empty_window_shows_zeros_and_empty_detail(loaded, client):
    # 25 A classes and 25 B classes overall, but A21..A25 only pair with
    # B01..B20, so the A21..A25 × B21..B25 window has no transitions at all.
    rows_a = [[a(i)] * N for i in range(1, N + 1)]
    rows_b = [[b(j) for j in range(1, N + 1)] for _ in range(20)] + [
        [b(j) for j in range(1, 21)] + [b(1)] * 5 for _ in range(5)
    ]
    with loaded.app_context():
        services.apply_mapping(mapping_text())
        services.apply_sheet(
            "稀疏乡", "S1", grid_text(rows_a), grid_text(rows_b), 1000
        )
    sparse_id = townships(loaded)["稀疏乡"]
    token = token_of(page(client, sparse_id).get_data(as_text=True))

    response = page(client, sparse_id, token, page_a=2, page_b=2)
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    rows, totals, grand = matrix_cells(html)
    assert list(rows) == [f"A{i:02d}" for i in range(21, 26)]
    assert all(cell == 0 for row in rows.values() for cell in row[:-1])
    # Column totals are whole-table: B21..B25 each occur once per A class in
    # rows 1..20.
    assert totals == [20] * 5
    # Whole-table total while the window itself is empty.
    assert rows["A21"][-1] == 25
    assert grand == 20 * 25 + 5 * 25
    assert "当前窗口内没有发生转移的格" in html



def test_api_keeps_full_matrix_shape(loaded, client):
    tid = load_big(loaded)
    response = client.get(f"/api/townships/{tid}/transitions")
    assert response.status_code == 200
    payload = response.get_json()
    assert len(payload["matrix"]["classes_a"]) == N
    assert len(payload["matrix"]["classes_b"]) == N
    assert payload["matrix"]["grand"] == 75
    assert payload["pair_cells"] == 75
    # (A01, B01..B25) = 25, (Ai, B01) and (Ai, Bi) for i = 2..25 = 48.
    assert len(payload["transitions"]) == 73
    assert response.headers["X-State-Version"] == str(payload["version"])


def test_unrelated_changes_keep_snapshot_pageable(loaded, client):
    tid = load_big(loaded)
    first = page(client, tid)
    token = token_of(first.get_data(as_text=True))
    frozen_version = matrix_version(first)

    with loaded.app_context():
        # A mapping for a code no committed sheet uses.
        services.apply_mapping("A,zzz,其他\n")
        # A different township's sheet.
        services.apply_sheet(
            "别乡", "S9", grid_text([[a(1)]]), grid_text([[b(1)]]), 100
        )

    again = page(client, tid, token, page_a=2, page_b=1)
    assert again.status_code == 200
    assert matrix_version(again) == frozen_version
    assert "矩阵快照已失效" not in again.get_data(as_text=True)
    # The snapshot's own matrix is unchanged (rows 21..25, whole-table totals).
    rows, _, grand = matrix_cells(again.get_data(as_text=True))
    assert list(rows) == [f"A{i:02d}" for i in range(21, 26)]
    assert grand == 75


def test_unused_mapping_edit_and_revert_keeps_paging(loaded, client):
    tid = load_big(loaded)
    token = token_of(page(client, tid).get_data(as_text=True))
    with loaded.app_context():
        services.apply_mapping("A,a99,未用类\n")
        services.apply_mapping("A,a99,\n")
    assert page(client, tid, token, page_a=2, page_b=2).status_code == 200


def test_same_township_sheet_change_invalidates_snapshot(loaded, client):
    tid = load_big(loaded)
    token = token_of(page(client, tid).get_data(as_text=True))

    with loaded.app_context():
        services.apply_sheet(
            "多类乡", "S1", grid_text([[a(1)]]), grid_text([[b(1)]]), 100
        )

    response = page(client, tid, token, page_a=2)
    assert response.status_code == 409
    html = response.get_data(as_text=True)
    assert "矩阵快照已失效" in html
    assert "刷新本页" in html
    # The expired page never leaks the new live matrix.
    assert 'class="matrix"' not in html

    fresh = page(client, tid)
    assert fresh.status_code == 200
    rows, _, grand = matrix_cells(fresh.get_data(as_text=True))
    assert list(rows) == ["A01"]
    assert grand == 1


def test_mapping_change_for_used_code_invalidates_snapshot(loaded, client):
    tid = load_big(loaded)
    token = token_of(page(client, tid).get_data(as_text=True))
    with loaded.app_context():
        services.apply_mapping("A,a01,改名类\n")
    response = page(client, tid, token)
    assert response.status_code == 409
    assert "刷新本页" in response.get_data(as_text=True)


def test_unknown_or_evicted_token_prompts_refresh(loaded, client):
    tid = load_big(loaded)
    unknown = page(client, tid, token="not-a-real-token")
    assert unknown.status_code == 409
    assert "刷新本页" in unknown.get_data(as_text=True)

    token = token_of(page(client, tid).get_data(as_text=True))
    services.drop_matrix_snapshot(token)
    evicted = page(client, tid, token)
    assert evicted.status_code == 409
    assert "刷新本页" in evicted.get_data(as_text=True)


def test_token_is_bound_to_its_township(loaded, client):
    tid = load_big(loaded)
    other = townships(loaded)["别乡"] if "别乡" in townships(loaded) else None
    if other is None:
        with loaded.app_context():
            services.apply_sheet(
                "别乡", "S9", grid_text([[a(1)]]), grid_text([[b(1)]]), 100
            )
        other = townships(loaded)["别乡"]
    token = token_of(page(client, tid).get_data(as_text=True))
    assert page(client, other, token).status_code == 409


def test_reopening_unchanged_page_reuses_snapshot(loaded, client):
    tid = load_big(loaded)
    first = page(client, tid)
    token = token_of(first.get_data(as_text=True))
    # Another tab opening the same unchanged township shares the same matrix.
    assert token_of(page(client, tid).get_data(as_text=True)) == token
    assert page(client, tid, token, page_a=2).status_code == 200


def test_out_of_range_pages_clamp_to_edges(loaded, client):
    tid = load_big(loaded)
    token = token_of(page(client, tid).get_data(as_text=True))
    high = page(client, tid, token, page_a=99, page_b=99)
    assert high.status_code == 200
    rows, _, _ = matrix_cells(high.get_data(as_text=True))
    assert list(rows) == [f"A{i:02d}" for i in range(21, 26)]

    low = page(client, tid, token, page_a=0, page_b=-3)
    assert low.status_code == 200
    rows_low, _, _ = matrix_cells(low.get_data(as_text=True))
    assert list(rows_low)[0] == "A01"
