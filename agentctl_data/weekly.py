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


def week_totals(db, start, version=None, digest=None):
    begin = (start - date(1970, 1, 1)).days * 86400000
    rows = db.execute(
        "SELECT t.project,t.state,t.via,t.input_tokens,t.output_tokens,t.recommended,u.sample "
        "FROM turns t LEFT JOIN desktop_usage u USING(id) WHERE t.started_ms>=? AND t.started_ms<?",
        (begin, begin + 7 * 86400000))
    groups = {}
    total = {}

    def add(group, row, sample):
        if not group:
            group.update(detailed_output=None, uncached=None, turns=0, completed=0, measured=0, interrupted=0, partial=0,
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
            group["uncached"] = group["detailed_input"] - group["cached"]
            group["detailed_output"] = (group["detailed_output"] or 0) + counts["output_tokens"]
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
    label = week_id(start)
    batches = [json.loads(row[0]) for row in db.execute(
        "SELECT summary FROM skill_trials WHERE week=? ORDER BY batch", (label,))]
    end = begin + 7 * 86400000
    choices = db.execute(
        "SELECT count(*), count(c.selected), coalesce(sum(c.helper),0) FROM turns t "
        "JOIN skill_choices c USING(id) WHERE t.started_ms>=? AND t.started_ms<?", (begin, end)).fetchone()
    runtime = [dict(event=r[0], version=r[1], matches=bool(r[2]), threads=r[3]) for r in db.execute(
        "SELECT event,version,version=? AND digest=?,count(*) FROM hook_health "
        "WHERE seen_ms>=? AND seen_ms<? GROUP BY 1,2,3 ORDER BY 1,2,3",
        (version, digest, begin, end))] if digest else []
    studies = [json.loads(row[0]) for row in db.execute(
        "SELECT report FROM context_batches WHERE created_ms>=? AND created_ms<? ORDER BY created_ms",
        (begin, end))]
    return dict(week=label, total=total or None, projects=groups, comparisons=batches, context_studies=studies,
                choices=dict(observed=choices[0], selected=choices[1], helper=choices[2]),
                runtime=runtime, expected_version=version)


def weekly_report(db, label=None):
    day = week_start(label)
    if __name__ == "__main__":
        version, digest = HOOK_VERSION, sha256(Path(__file__).read_bytes()).hexdigest()
    else:
        from agentctl_data import daily, daily_setup
        version = daily.HOOK_VERSION
        digest = daily_setup.bundle_digest()
    current = week_totals(db, day, version, digest)
    prior = week_totals(db, day - timedelta(days=7), version, digest)
    return dict(schema="agentctl.weekly.v1", timezone="UTC", current=current, previous=prior,
                savings_tokens=None, scope="By turn start. Partial usage is separate. Imported comparisons are separate from daily usage.")


def comparison_lines(batches):
    lines = ["", "## Skill 成對實測", ""]
    if not batches:
        return lines + ["本週沒有匯入成對實測。日常讀取次數不能用來推算節省量。"]
    lines += ["每題四項檢查。Token 差額為基準減去實測，正數代表少用，負數代表多用。"
              "相同基準可能用於兩種比較，不能將差額相加。"]
    verdict = {"inconclusive": "證據不足", "regressed": "有退步", "improved": "得分提高",
               "unchanged": "得分相同"}
    for batch in batches:
        used = f"{batch['measured_tokens']:,}" if batch['measured_tokens'] is not None else "—"
        lines += ["", f"### {batch['model']} · {batch['effort']} · {batch['batch'][:10]}", "",
                  f"有用量的呼叫 {batch['measured_calls']}/{batch['planned_calls']}，共 {used} Token，基準只計一次。", "",
                  "| 專案 / Skill | 條件（基準 → 實測） | 完整題數 | 得分（基準 → 實測） | Token（基準 → 實測） | 差額 | 判讀 |",
                  "|---|---|---:|---:|---:|---:|---|"]
        notes = []
        for g in batch["groups"]:
            n = g["pairs"]
            variant = {"skill": "無 → 指引", "helper": "無 → 指引＋擷取",
                       "helper_vs_skill": "指引 → 指引＋擷取"}[g["variant"]]
            score = f"{g['baseline_score']} → {g['score']} / {4*n}" if n else "—"
            usage = f"{g['base_tokens']:,} → {g['trial_tokens']:,}" if n else "—"
            change = f"{g['saved_tokens']:+,} ({g['saved_percent']:+.2f}%)" if n else "—"
            lines.append(f"| {g['project']} / {g['skill']} `{g['revision'][:8]}` | {variant} | {n}/{n+len(g['incomplete'])}"
                         f" | {score} | {usage} | {change} | {verdict[g['quality']]} |")
            if g["equal_quality_savings"] is not None and g["saved_tokens"] > 0:
                notes.append(f"- {g['skill']}（{variant}）兩組都全對，少用 {g['saved_tokens']:,} Token。")
            for label, key in (("退步", "regressions"), ("未完成", "incomplete")):
                if g[key]:
                    notes.append(f"- {g['skill']}（{variant}）{label}題目 " + ", ".join(g[key]))
        if notes:
            lines += ["", *notes]
    return lines + ["", "這些是特定版本與測試題的結果。只有兩邊都全對且證據完整時，才列為同品質節省量。"
                    "評測不計入日常用量，也不外推整週收益。"]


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
    if g:
        lines += ["", f"完成且有明細的用量 · 未快取輸入 {show(g['uncached'])} · 快取輸入 {show(g['cached'])} · "
                  f"輸出 {show(g['detailed_output'])}。快取已包含在總輸入中。"]
    for study in now["context_studies"]:
        lines += ["", "## 上下文對照 · 匯入當週", "",
                  "每題四項檢查，測試用量另列。單項退步或缺少證據會阻止自動擷取。", "",
                  "| 專案 / 函式 | 完整 → 節錄 Token | 得分 | 少用 Token | 判定 |",
                  "|---|---:|---:|---:|---|"]
        for case in study["decisions"]:
            a, b = (case["usage"].get(k) for k in ("full", "focused"))
            counts = f"{a['total']:,} → {b['total']:,}" if a and b else "—"
            scores = f"{a['score']} → {b['score']}" if a and b else "—"
            note = case["verdict"] + (f" · 退步項目 {case['lost']}" if case["lost"] else "")
            lines.append(f"| {case['project']} / "+chr(96)+case["symbol"]+chr(96)+
                         f" | {counts} | {scores} | {show(case['saved'])} | {note} |")
    choice = now["choices"]
    lines += ["", "## Hook 與技能選擇", "",
              f"預期版本 {now['expected_version']}。每個對話的各事件只保留最後一次觀測，並非歷史總次數。"]
    if not now["runtime"]:
        lines.append("本週未觀測到 Hook 版本。")
    for event in now["runtime"]:
        status = "相符" if event["matches"] else "版本或摘要不同"
        lines.append(f"- {event['event']} · {event['version']} · {event['threads']} 個對話 · {status}")
    if any(not e["matches"] and e["event"] == "UserPromptSubmit" for e in now["runtime"]):
        lines.append("有對話仍記錄舊版送出事件。請在該對話執行 daily doctor，確認信任設定，重開後再核對。")
    if choice["observed"]:
        lines.append(f"已檢查 {choice['observed']} 輪，依實測推薦 {choice['selected']} 輪，"
                     f"其中建議擷取日誌 {choice['helper']} 輪。推薦不代表已執行。")
    else:
        lines.append("本週尚無新版技能選擇紀錄。")
    lines += comparison_lines(now["comparisons"])
    if not any(prior[k] for k in ("total", "comparisons", "context_studies")):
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
        if label is None and any(report["previous"][k] for k in ("total", "comparisons", "context_studies")):
            reports.append(weekly_report(db, report["previous"]["week"]))
        for item in reports:
            if not any(item["current"][k] for k in ("total", "comparisons", "context_studies")):
                continue
            name = item["current"]["week"]
            content = week_markdown(item).encode()
            if item["current"]["comparisons"] or item["current"]["context_studies"]:
                # Older observers can still regenerate the legacy weekly filename.
                write_week(directory / (name + "-skills.md"), content)
            write_week(directory / (name + ".md"), content)
        return report


def write_week(dest, content):
    directory = dest.parent
    if dest.is_symlink() or (dest.exists() and not dest.is_file()):
        raise ValueError("Invalid report path")
    if dest.exists():
        with dest.open("rb") as stream:
            if stream.read(len(content) + 1) == content:
                return
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as temp:
        temp.write(content)
    try:
        os.replace(temp.name, dest)
    finally:
        if os.path.exists(temp.name):
            os.unlink(temp.name)
