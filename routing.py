"""Task routing and model selection without external dependencies."""

import re


def _terms(pattern: str) -> re.Pattern[str]:
    # Treat adjacent CJK text as a boundary for English words.
    return re.compile(rf"(?<![a-z0-9_])(?:{pattern})(?![a-z0-9_])", re.IGNORECASE)


_CRITICAL = (
    (
        "涉及正式環境或上線操作",
        re.compile(
            r"部署(?:到|至)?(?:正式|生產)環境|(?:正式|生產)環境(?:部署|回滾|(?:資料庫|資料|結構)?遷移)"
            r"|發布至正式環境|上線部署"
        ),
        _terms(
            r"deploy(?:ing|ment)?\s+(?:[^.;\n]{1,60}\s+)?(?:to\s+)?prod(?:uction)?|prod(?:uction)?\s+"
            r"(?:deploy(?:ment)?|rollback|(?:(?:database|data|schema)\s+)?migrations?)"
        ),
    ),
    (
        "涉及不可逆的資料或版本操作",
        re.compile(
            r"永久刪除|清空資料庫|刪庫|刪除(?:(?:正式|生產)(?:環境)?)?資料(?:庫)?|強制推送"
            r"|不可逆|匯出個資|格式化(?:硬碟|磁碟|磁區)"
        ),
        _terms(
            r"(?:drop|truncate|delete)\s+(?:the\s+)?(?:database|table)|force[- ]push|push\s+(?:-f|--force(?:-with-lease)?)"
            r"|irreversible|permanently\s+delet(?:e|ing)|wipe\s+(?:the\s+)?(?:disk|database|drive)"
        ),
    ),
    (
        "涉及安全、憑證或存取權限",
        re.compile(r"資安漏洞|安全漏洞|權限繞過|修改權限|撤銷權限|憑證外洩|金鑰洩漏|輪替金鑰|重設密碼|停用驗證"),
        _terms(
            r"security\s+vulnerabilit(?:y|ies)|authentication\s+bypass|privilege\s+escalation"
            r"|(?:grant|revoke)\s+(?:admin|root|production|privileged)"
            r"|(?:rotate|revoke|leak|expose)\s+(?:(?:an?|the)\s+)?(?:api[- ]keys?|secrets?|credentials?)"
            r"|reset\s+(?:the\s+)?password"
        ),
    ),
    (
        "涉及實際金流或下單",
        re.compile(r"實際下單|執行交易|提交交易|執行付款|轉帳至|提領資金"),
        _terms(
            r"(?:submit|execute|place)\s+(?:(?:an?|the)\s+)?(?:trade|live\s+order|payment)"
            r"|transfer\s+(?:money|funds)|withdraw\s+funds"
        ),
    ),
)

_COMPLEX = (
    (
        "涉及架構調整或跨模組變更",
        re.compile(
            r"架構(?:設計|調整|重構)|(?:重新設計|重構|重寫)(?:整個|多個|核心|系統|架構)|跨(?:模組|服務|系統)|分散式系統"
        ),
        _terms(
            r"architectural\s+(?:change|refactor|redesign)|(?:system|architecture)\s+(?:design|redesign)"
            r"|(?:cross|multi)[- ](?:module|service|system)s?|distributed\s+systems?"
            r"|(?:rewrite|redesign)\s+(?:the\s+)?(?:entire|whole|core|system|architecture)"
        ),
    ),
    (
        "涉及遷移、並行或效能診斷",
        re.compile(r"(?:資料庫|資料|模式|結構|系統)遷移|競態條件|死鎖|並行問題|併發問題|效能瓶頸"),
        _terms(
            r"(?:database|data|schema|system)\s+migrations?|race\s+conditions?|deadlocks?"
            r"|concurrency\s+(?:bugs?|issues?)|performance\s+bottlenecks?"
        ),
    ),
)

_SIMPLE_ZH = re.compile(
    r"(?:修正|更正|修復)[^，。；\n]{0,24}(?:錯字|拼字|標點)"
    r"|格式化|文字潤飾|文案微調|純文字翻譯|調整縮排|重新命名變數"
)
_SIMPLE_EN = _terms(
    r"typos?|spelling\s+(?:fix|correction)|(?:fix|correct)\s+(?:(?:a|the)\s+)?(?:spelling|punctuation)"
    r"|(?:text|copy)[- ]only|(?:format|reformat)\s+(?:(?:a|the)\s+)?(?:text|markdown|one\s+file)"
    r"|(?:rename|renaming)\s+(?:(?:a|the|one)\s+)?(?:local\s+)?variable"
)
_MIXED_ZH = re.compile(r"並且|同時|以及|接著|然後|另外|新增|實作|整合|修復(?:錯誤|問題)|重構|調查|除錯|測試")
_MIXED_EN = _terms(r"and|also|then|implement|integrate|refactor|investigate|debug|tests?|bugs?")


def _matching_reasons(task: str, rules: tuple) -> list[str]:
    return [reason for reason, chinese, english in rules if chinese.search(task) or english.search(task)]


def classify(task: str, files: int | None = None) -> tuple[str, list[str]]:
    """Return a task's risk and complexity tier with Chinese reasons."""
    if files is not None and files < 0:
        raise ValueError("檔案數不可為負數")

    reasons = _matching_reasons(task, _CRITICAL)
    if reasons:
        return "critical", reasons

    reasons = _matching_reasons(task, _COMPLEX)
    if files is not None and files >= 6:
        reasons.append(f"涉及 {files} 個檔案，變更範圍較大")
    if reasons:
        return "complex", reasons

    simple = _SIMPLE_ZH.search(task) or _SIMPLE_EN.search(task)
    mixed = _MIXED_ZH.search(task) or _MIXED_EN.search(task)
    if simple and not mixed and (files is None or files <= 2):
        return "simple", ["工作描述符合範圍有限的文字、格式或命名修改"]

    return "standard", ["工作範圍需要一般程度的分析與驗證"]


_EFFORT_ORDER = ("minimal", "low", "medium", "high", "xhigh", "max", "ultra", "persistent")


def select_model(preferred: str, effort: str, available: dict[str, list[str]]) -> tuple[str, str]:
    """Prefer exact effort, then higher effort, then the highest available lower effort."""
    models = [preferred] if preferred in available else []
    models.extend(model for model in available if model != preferred)
    for model in models:
        if effort in available[model]:
            return model, effort

    if effort in _EFFORT_ORDER:
        rank = _EFFORT_ORDER.index(effort)
        stronger = _EFFORT_ORDER[rank + 1:]
        weaker = _EFFORT_ORDER[:rank][::-1]
        for candidate in stronger + weaker:
            for model in models:
                if candidate in available[model]:
                    return model, candidate

    raise ValueError(f"找不到與推理強度 {effort!r} 相容的可用模型")
