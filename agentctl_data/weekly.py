"""UTC ISO weeks from private journal summaries. No transcript access."""
from datetime import date, datetime, timedelta, timezone
import json
import os
import tempfile


def week_id(day):
    year, week, _ = day.isocalendar()
    return f"{year}-W{week:02d}"


def week_start(label):
    if label is None:
        day = datetime.now(timezone.utc).date()
        return day - timedelta(days=day.weekday())
    day = date.fromisocalendar(int(label[:4]), int(label[6:]), 1)
    if week_id(day) != label or day.year < 1970 or day.year > 9998:
        raise ValueError("Expected YYYY-Www")
    return day


def week_totals(db, start):
    begin = (start - date(1970, 1, 1)).days * 86400000
    rows = db.execute(
        "SELECT t.project,t.state,t.via,t.input_tokens,t.output_tokens,t.recommended,u.sample "
        "FROM turns t LEFT JOIN desktop_usage u USING(id) WHERE t.started_ms>=? AND t.started_ms<?",
        (begin, begin + 7 * 86400000))
    groups = {}
    total = {}

    def add(group, row, sample):
        if not group:
            group.update(turns=0, completed=0, measured=0, interrupted=0, partial=0,
                         pending=0, unknown=0, inconsistent=0, reconciled=0, recovered=0,
                         tokens=None, partial_tokens=None, cached=None, detailed_input=None,
                         suggested_turns=0, read_turns=0, matched_turns=0, observable_turns=0)
        group["turns"] += 1
        group["recovered"] += row["via"] == "recovered"
        group["inconsistent"] += sample.get("status") == "inconsistent"
        counts = sample.get("usage")
        if row["state"] == "interrupted":
            group["interrupted"] += 1
            if sample.get("status") == "partial" and counts:
                group["partial"] += 1
                group["partial_tokens"] = (group["partial_tokens"] or 0) + counts["total_tokens"]
            return
        if row["state"] == "started":
            group["pending"] += 1
            return
        group["completed"] += 1
        reads = sample.get("reads")
        if "/" in row["project"] and reads is not None:
            hints = json.loads(row["recommended"])
            group["observable_turns"] += 1
            group["suggested_turns"] += bool(hints)
            group["read_turns"] += bool(reads)
            group["matched_turns"] += bool(set(hints).intersection(reads))
        if counts and sample["status"] in ("verified", "reconciled"):
            group["reconciled"] += sample["status"] == "reconciled"
            group["detailed_input"] = (group["detailed_input"] or 0) + counts["input_tokens"]
            group["cached"] = (group["cached"] or 0) + counts["cached_input_tokens"]
            amount = counts["total_tokens"]
        elif row["input_tokens"] is not None:
            amount = row["input_tokens"] + row["output_tokens"]
        else:
            group["unknown"] += 1
            return
        group["tokens"] = (group["tokens"] or 0) + amount
        group["measured"] += 1

    for row in rows:
        sample = json.loads(row["sample"] or "{}")
        add(total, row, sample)
        add(groups.setdefault(row["project"], {}), row, sample)
    for g in [total, *groups.values()]:
        if not g:
            continue
        def ratio(n, d):
            return round(100 * g[n] / g[d], 2) if g[d] else None
        g.update(coverage_percent=ratio("measured", "completed"),
                 cache_percent=ratio("cached", "detailed_input"),
                 matched_percent=ratio("matched_turns", "suggested_turns"),
                 mean_tokens=round(g["tokens"] / g["measured"], 1) if g["measured"] else None)
    return dict(week=week_id(start), total=total or None, projects=groups)


def weekly_report(db, label=None):
    day = week_start(label)
    current = week_totals(db, day)
    prior = week_totals(db, day - timedelta(days=7))
    return dict(schema="agentctl.weekly.v1", timezone="UTC", current=current, previous=prior,
                savings_tokens=None, scope="By turn start. Partial usage is separate. No paired savings evidence.")


def week_markdown(report):
    now, prior = report["current"], report["previous"]
    lines = [f"# Token 使用週報 · {now['week']} UTC", "",
             "按每輪開始時間分組，當週資料仍會變動。破折號代表缺少證據或無適用分母。", "",
             "| 期間或專案 | 總輪次 | 已計量 / 完成 | 完成 Token | 平均 Token | 輸入快取 % | 中斷 | 中斷已知 Token | 待結算 | 計數異常 | 已校正 |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]

    def show(n):
        return f"{n:,}" if n is not None else "—"

    def render(label, g):
        if g:
            fields = [label, show(g["turns"]), f"{g['measured']} / {g['completed']}"]
            fields += [show(g[k]) for k in ("tokens", "mean_tokens", "cache_percent", "interrupted",
                                             "partial_tokens", "pending", "inconsistent", "reconciled")]
            lines.append("| " + " | ".join(fields) + " |")

    render(now["week"], now["total"])
    render(prior["week"], prior["total"])
    for name, group in sorted(now["projects"].items()):
        render(name, group)
    g = now["total"]
    if g:
        lines += ["", f"完成輪次計量率 {show(g['coverage_percent'])}%。已補回 {g['recovered']} 輪，"
                  f"有局部用量證據的中斷共 {g['partial']} 輪。中斷用量另列，補帳與校正不重複相加。",
                  "", f"可檢查技能讀取的具名完成輪次共 {g['observable_turns']} 輪，其中 {g['read_turns']} 輪觀察到讀取。"
                  f"有推薦的 {g['suggested_turns']} 輪中，{g['matched_turns']} 輪讀取了推薦的技能。"]
    if not prior["total"]:
        lines += ["", "前一週沒有紀錄。"]
    return "\n".join(lines + ["", "快取率只含有明細的輸入。技能讀取不代表任務成功，沒有同題對照就不推算節省量或費用。", ""])


def publish_weeks(folder, db, label=None):
    """Refresh the active week and roll over the last week on subsequent activity."""
    directory = folder / "weekly"
    directory.mkdir(exist_ok=True, mode=0o700)
    if directory.is_symlink():
        raise ValueError("Linked report directory")
    with db:
        db.execute("BEGIN IMMEDIATE")
        report = weekly_report(db, label)
        reports = [report]
        if label is None and report["previous"]["total"]:
            reports.append(weekly_report(db, report["previous"]["week"]))
        for item in reports:
            if not item["current"]["total"]:
                continue
            dest = directory / (item["current"]["week"] + ".md")
            if dest.is_symlink() or (dest.exists() and not dest.is_file()):
                raise ValueError("Invalid report path")
            content = week_markdown(item).encode()
            if dest.exists():
                with dest.open("rb") as stream:
                    if stream.read(len(content) + 1) == content:
                        continue
            with tempfile.NamedTemporaryFile(dir=directory, delete=False) as temp:
                temp.write(content)
            try:
                os.replace(temp.name, dest)
            finally:
                if os.path.exists(temp.name):
                    os.unlink(temp.name)
        return report
