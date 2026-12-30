"""Extract explicitly requested UTF-8 evidence without running the input."""
import ast
from hashlib import sha256
import re


def focus(text, *, symbols=(), log=False, radius=4, limit=16384):
    if not isinstance(text, str) or not text or len(text.encode()) > 524288 or "\x00" in text:
        raise ValueError("Expected up to 512 KiB of UTF-8 text")
    if not 256 <= limit <= 65536 or not 0 <= radius <= 20 or bool(log) == bool(symbols):
        raise ValueError("Choose symbols or a log and a valid budget")
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    ranges = set()
    if log:
        hits = [i for i, line in enumerate(lines)
                if re.search(r"\b(?:error|fatal|failed|panic|traceback)\b|\w+(?:Error|Exception):|錯誤|失敗",
                             line, re.I)]
        if not hits:
            raise ValueError("No failure anchor. Inspect the original.")
        for i in (hits[0], hits[-1]):
            ranges.add((max(i-radius, 0), min(i+radius+1, len(lines))))
    else:
        if len(symbols) > 8 or not all(isinstance(s, str) and s.isidentifier() for s in symbols):
            raise ValueError("Expected at most eight top-level Python names")
        try:
            body = ast.parse(text).body
        except (SyntaxError, RecursionError, OverflowError) as exc:
            raise ValueError("Cannot safely parse Python") from exc
        for name in symbols:
            matches = [n for n in body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                       and n.name == name]
            if len(matches) != 1:
                raise ValueError("Name absent or ambiguous. Inspect the original.")
            node = matches[0]
            ranges.add((min([node.lineno] + [n.lineno for n in node.decorator_list])-1, node.end_lineno))
    spans = []
    for start, end in sorted(ranges):
        if spans and start <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], end)
        else:
            spans.append([start+1, end])
    excerpt = "\n\n".join(f"[lines {start}-{end}]\n" + "\n".join(lines[start-1:end])
                           for start, end in spans)
    if len(excerpt.encode()) > limit:
        raise ValueError("Excerpt exceeds budget. Narrow the request or raise the limit.")
    return dict(schema="agentctl.context.v1", sha256=sha256(text.encode()).hexdigest(),
                source_bytes=len(text.encode()), excerpt_bytes=len(excerpt.encode()),
                spans=spans, text=excerpt, scope="Selected lines only. Check dependencies in the original.")
