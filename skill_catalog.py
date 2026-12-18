"""Consume skillctl list output as data only. Never load code from the catalog."""
import re

# Hints are deliberately conservative. Explicit names work for any installed skill.
HINTS = {
    "replay-release-check": (r"固定測資|保留樣本|重播驗收|回歸驗收|replay regression", "tester"),
    "skillctl-manager": (r"技能管理|納管技能|管理技能|manage skills", "implementer"),
    "taiwan-equity-universe": (r"全台股|上市上櫃普查|選股初篩", "researcher"),
    "taiwan-portfolio-review": (r"台股持倉|台股投資組合", "researcher"),
}


def recommend(task, catalog, roles):
    if not isinstance(catalog, dict) or not isinstance(catalog.get("skills"), list):
        raise ValueError("需要 skillctl list 的 JSON 輸出")
    versioned = "schema" in catalog
    if versioned and catalog["schema"] != "skillctl.catalog.v1":
        raise ValueError("Unsupported skill catalog schema")
    seen = set()
    result = {}
    for row in catalog["skills"]:
        if not isinstance(row, dict) or not isinstance(row.get("status"), str):
            raise ValueError("技能狀態格式錯誤")
        name = row.get("name")
        if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}", name):
            raise ValueError("無效的技能名稱")
        if versioned:
            if (name in seen or not isinstance(row.get("sha256"), str)
                    or not re.fullmatch("[0-9a-f]{64}", row["sha256"])):
                raise ValueError("Duplicate skill or invalid SHA-256")
            seen.add(name)
        if row["status"] not in ("current", "local-only") or name == "agentctl-manager":
            continue
        hint, role = HINTS.get(name, (None, "lead"))
        explicit = re.search(r"(?<![a-z0-9_-])" + re.escape(name) + r"(?![a-z0-9_-])", task, re.I)
        if explicit or (hint and re.search(hint, task, re.I)):
            result[name] = dict(name=name, role=role if role in roles else "lead",
                                match="explicit" if explicit else "keyword")
            if versioned:
                result[name]["sha256"] = row["sha256"]
    return list(result.values())
