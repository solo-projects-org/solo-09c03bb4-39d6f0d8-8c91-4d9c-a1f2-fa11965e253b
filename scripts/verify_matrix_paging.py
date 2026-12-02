#!/usr/bin/env python3
"""Live-server check for paged township matrices.

Assumes a server started the same way as the Compose entrypoint, e.g.:

    LEDGER_DB=/tmp/ledger-live.sqlite3 SAMPLE_DIR=/workspace/samples \
        python -m app.cli seed --db /tmp/ledger-live.sqlite3 --samples /workspace/samples
    LEDGER_DB=/tmp/ledger-live.sqlite3 SAMPLE_DIR=/workspace/samples \
        gunicorn --workers 1 --threads 8 --bind 127.0.0.1:8765 app.main:app

This script is intentionally independent of the Flask test client: it uses real
HTTP requests so the rendered HTML and snapshot lifecycle are exercised end to
end.  It creates its own township "分页自测乡" with 25 A classes and 25 B
classes, so it does not disturb the seeded sample data.
"""

from __future__ import annotations

import argparse
import re
import sys
import time

import json
import urllib.error
import urllib.parse
import urllib.request

N = 25
TOWNSHIP = "分页自测乡"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


OPEN = urllib.request.build_opener(NoRedirect)


def request(base: str, method: str, path: str, body: bytes | None = None,
            content_type: str | None = None):
    req = urllib.request.Request(base + path, data=body, method=method)
    if content_type:
        req.add_header("Content-Type", content_type)
    try:
        with OPEN.open(req, timeout=60) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


def multipart(fields: dict[str, str], files: dict[str, tuple[str, bytes]]):
    boundary = "----pagecheck-%d" % time.time_ns()
    chunks = []
    for name, value in fields.items():
        chunks.append(
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"'
                f"\r\n\r\n{value}\r\n"
            ).encode()
        )
    for name, (filename, data) in files.items():
        chunks.append(
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="{name}";'
                f' filename="{filename}"\r\nContent-Type: text/csv\r\n\r\n'
            ).encode()
            + data
            + b"\r\n"
        )
    chunks.append(f"--{boundary}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def post_form(base, path, fields, files=None):
    body, ctype = multipart(fields, files or {})
    return request(base, "POST", path, body, ctype)


def a(i):
    return f"a{i:02d}"


def b(i):
    return f"b{i:02d}"


def mapping_text():
    lines = []
    for i in range(1, N + 1):
        lines.append(f"A,{a(i)},A{i:02d}")
        lines.append(f"B,{b(i)},B{i:02d}")
    return "\n".join(lines) + "\n"


def grid(rows):
    return ("\n".join(",".join(r) for r in rows) + "\n").encode()


def big_sheet():
    # Expected: (A01,B01)=3, (A01,Bi>=2)=1, (Ai>=2,B01)=1, (Ai>=2,Bi)=1.
    diag = [a(i) for i in range(1, N + 1)]
    rows_a = [diag, [a(1)] * N, diag]
    rows_b = [
        [b(i) for i in range(1, N + 1)],
        [b(i) for i in range(1, N + 1)],
        [b(1)] * N,
    ]
    return grid(rows_a), grid(rows_b)


def townships(base):
    status, text = request(base, "GET", "/api/townships")
    assert status == 200, (status, text[:200])
    return json.loads(text)


def matrix(html: str):
    block = re.search(r'<table class="matrix">(.*?)</table>', html, re.S)
    assert block, "矩阵表缺失"
    rows, totals, grand = {}, None, None
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", block.group(1), re.S):
        head = re.search(r"<th>(.*?)</th>", tr, re.S)
        cells = re.findall(r"<td>(.*?)</td>", tr, re.S)
        if not head or not cells:
            continue
        label = re.sub(r"<[^>]*>", " ", head.group(1)).split()[0]
        values = [int(re.sub(r"<[^>]*>", " ", c).split()[0]) for c in cells]
        if label == "列合计":
            totals, grand = values[:-1], values[-1]
        else:
            rows[label] = values
    assert totals is not None
    return rows, totals, grand


def token_of(html: str):
    m = re.search(r"token=([A-Za-z0-9_-]+)", html)
    assert m, "页面未给出快照令牌"
    return m.group(1)


def get_page(base, tid, token=None, page_a=1, page_b=1):
    query = {"page_a": page_a, "page_b": page_b}
    if token:
        query["token"] = token
    return request(base, "GET", f"/townships/{tid}?" + urllib.parse.urlencode(query))


def detail_pairs(html: str):
    block = re.search(r"<h3>逐对明细（当前窗口）</h3>(.*?)</section>", html, re.S)
    if not block:
        return []
    return re.findall(r"<tr><td>(A\d+)</td><td>(B\d+)</td>", block.group(1))


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8765")
    parser.add_argument("--other-township", default="河西乡")
    args = parser.parse_args(argv)
    base = args.base_url.rstrip("/")
    failures = []

    def check(condition, message):
        print(("  [OK] " if condition else "  [FAIL] ") + message)
        if not condition:
            failures.append(message)
    status, _ = request(base, "GET", "/")
    assert status == 200, f"服务不可用：{status}"
    print(f"服务可用：{base}")

    print("== 1. 准备 25×25 地类的乡镇数据 ==")
    status, _ = post_form(base, "/mapping", {"mapping_text": mapping_text()})
    check(status in (302, 200), f"提交 50 条对照 -> HTTP {status}")
    sheet_a, sheet_b = big_sheet()
    status, _ = post_form(
        base,
        "/sheets",
        {"township": TOWNSHIP, "name": "PAGE-01"},
        {"file_a": ("a.csv", sheet_a), "file_b": ("b.csv", sheet_b)},
    )
    check(status in (302, 200), f"提交 25×25 图幅 -> HTTP {status}")
    state = townships(base)
    tid = next(
        (t["id"] for t in state["townships"] if t["name"] == TOWNSHIP), None
    )
    assert tid is not None, "自测乡镇未入库"
    print(f"乡镇 id={tid}")

    print("== 2. 打开页面，固定快照，检查首页窗口 ==")
    status, first = get_page(base, tid)
    check(status == 200, f"打开乡镇页 -> HTTP {status}")
    token = token_of(first)
    rows, totals, grand = matrix(first)
    check(list(rows) == [f"A{i:02d}" for i in range(1, 21)], "A 期首页为前 20 个地类")
    check(len(rows["A01"]) == 21, "A 期每页 20 格 + 行合计")
    check(rows["A01"][0] == 3 and rows["A01"][1:20] == [1] * 19, "窗口内格子按快照展开且含 0 无转移格")
    check(rows["A02"][:20] == [1, 1] + [0] * 18, "窗口内无转移格显示 0")
    check(rows["A01"][-1] == 27 and rows["A02"][-1] == 2, "行合计按全表计算")
    check(totals[0] == 27 and totals[1] == 2, "列合计按全表计算")
    check(grand == 75, "总计按全表计算")
    pairs = detail_pairs(first)
    check(bool(pairs) and all(int(x[1:]) <= 20 and int(y[1:]) <= 20 for x, y in pairs),
          "逐对明细只含当前窗口")

    print("== 3. 四个窗口跨页核对 ==")
    window_total = 0
    row_totals = {}
    col_sums = [0, 0]
    for pa in (1, 2):
        for pb in (1, 2):
            status, html = get_page(base, tid, token, pa, pb)
            check(status == 200, f"翻到 A 第 {pa} 页 / B 第 {pb} 页 -> HTTP {status}")
            page_rows, page_totals, page_grand = matrix(html)
            for label, cells in page_rows.items():
                window_total += sum(cells[:-1])
                row_totals[label] = cells[-1]
            if pa == 1:
                for i, value in enumerate(page_totals):
                    col_sums[pb - 1] += value
            check(page_grand == 75, f"窗口 ({pa},{pb}) 总计仍为全表 75")
            window_pairs = detail_pairs(html)
            expected_lo = 21 if pa == 2 else 1
            expected_hi = 25 if pa == 2 else 20
            check(
                all(expected_lo <= int(x[1:]) <= expected_hi
                    and (1 if pb == 1 else 21) <= int(y[1:]) <= (20 if pb == 1 else 25)
                    for x, y in window_pairs),
                f"窗口 ({pa},{pb}) 明细未越界",
            )
    check(window_total == 75, f"所有窗口格子求和 = 全表总计 75（实际 {window_total}）")
    check(row_totals.get("A21") == 2 and row_totals.get("A01") == 27, "跨页行合计一致")
    check(col_sums == [65, 10], f"跨页列合计 = 全表（实际 {col_sums}）")

    print("== 4. 其他乡镇换图 / 未使用对照：仍可翻页 ==")
    status, _ = post_form(
        base,
        "/sheets",
        {"township": args.other_township, "name": "OTHER-01"},
        {"file_a": ("a.csv", grid([["a01"]])), "file_b": ("b.csv", grid([["b01"]]))},
    )
    check(status in (302, 200), f"其他乡镇换图 -> HTTP {status}")
    status, _ = post_form(base, "/mapping", {"mapping_text": "A,a99,未用类"})
    check(status in (302, 200), f"新增未使用代码对照 -> HTTP {status}")
    status, html = get_page(base, tid, token, 2, 2)
    check(status == 200, f"无关变更后继续翻页 -> HTTP {status}")
    check(matrix(html)[2] == 75, "无关变更后快照矩阵不变")
    status, _ = post_form(base, "/mapping", {"mapping_text": "A,a99,"})
    check(status in (302, 200), f"撤销未使用代码对照 -> HTTP {status}")
    status, _ = get_page(base, tid, token, 1, 2)
    check(status == 200, "撤销后仍可翻页")

    print("== 5. 本乡镇所用对照变更：提示刷新 ==")
    status, _ = post_form(base, "/mapping", {"mapping_text": "A,a01,改名类"})
    check(status in (302, 200), f"修改本乡镇所用代码对照 -> HTTP {status}")
    status, html = get_page(base, tid, token, 2, 1)
    check(status == 409, f"旧快照翻页 -> HTTP {status}（期望 409）")
    check("刷新本页" in html and "矩阵快照已失效" in html, "提示刷新且不返回旧/新矩阵")
    check('class="matrix"' not in html, "失效页未混入矩阵")
    status, refreshed = get_page(base, tid)
    check(status == 200, f"刷新后重新打开 -> HTTP {status}")
    new_rows, _, new_grand = matrix(refreshed)
    check(new_grand == 75, "刷新后取到新快照的矩阵（总计仍为 75）")
    check("A01" not in new_rows, "旧地类名 A01 已随对照变更消失")
    new_token = token_of(refreshed)
    status, last_page = get_page(base, tid, new_token, 2, 1)
    check(status == 200, "新快照可继续翻页")
    last_rows, _, last_grand = matrix(last_page)
    check("改名类" in last_rows and last_grand == 75, "刷新后的矩阵使用新对照")
    status, _ = get_page(base, tid, new_token, 2, 2)
    check(status == 200, "新快照第二轴翻页正常")

    print("== 6. 本乡镇换图：提示刷新 ==")
    status, _ = post_form(
        base,
        "/sheets",
        {"township": TOWNSHIP, "name": "PAGE-01"},
        {"file_a": ("a.csv", grid([["a01"]])), "file_b": ("b.csv", grid([["b01"]]))},
    )
    check(status in (302, 200), f"本乡镇换图 -> HTTP {status}")
    status, html = get_page(base, tid, new_token)
    check(status == 409 and "刷新本页" in html, f"换图后旧快照翻页 -> HTTP {status}（期望 409）")
    status, again = get_page(base, tid)
    check(status == 200, "换图后刷新重新打开")
    after_rows, _, after_grand = matrix(again)
    check(len(after_rows) == 1 and after_grand == 1, "刷新后矩阵为换图后的数据")

    print("== 7. 原转移查询 API 仍返回整表 ==")
    status, text = request(base, "GET", f"/api/townships/{tid}/transitions")
    check(status == 200, f"GET /api/townships/{tid}/transitions -> HTTP {status}")
    payload = json.loads(text)
    check(len(payload["matrix"]["classes_a"]) == 1, "API 矩阵为完整（此处换图后 1×1）")
    import http.client
    url = urllib.parse.urlparse(base)
    conn = http.client.HTTPConnection(url.hostname, url.port, timeout=30)
    conn.request("GET", f"/api/townships/{tid}/transitions")
    response = conn.getresponse()
    headers = dict(response.getheaders())
    response.read()
    conn.close()
    check(
        headers.get("X-State-Version", "").isdigit()
        and headers["X-State-Version"] == str(payload["version"]),
        "API 仍带 X-State-Version 且与响应体一致",
    )
    check(
        payload["pair_cells"] == sum(t["cells"] for t in payload["transitions"]),
        "API 明细与转移合计闭合",
    )

    print()
    if failures:
        print(f"失败 {len(failures)} 项：")
        for item in failures:
            print(" -", item)
        return 1
    print("全部检查通过：跨页合计闭合；无关变更可继续翻页；本乡镇换图/改对照提示刷新。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
