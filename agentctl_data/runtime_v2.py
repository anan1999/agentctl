"""Stable v2 entry. Execute only the bytes pinned by the reviewed command."""
from hashlib import sha256
from pathlib import Path
import re
import sys


def main():
    root = Path(__file__).parent
    if (not sys.flags.isolated or not sys.flags.no_site or len(sys.argv) != 2
            or not re.fullmatch("[0-9a-f]{64}", sys.argv[1])):
        raise ValueError("Expected an isolated, pinned observer")
    digest = sys.argv[1]
    path = root / digest / "codex_daily.py"
    if root.is_symlink() or path.parent.is_symlink() or path.is_symlink() or not path.is_file():
        raise ValueError("Unexpected observer location")
    with path.open("rb") as stream:
        source = stream.read(1048577)
    if len(source) > 1048576 or sha256(source).hexdigest() != digest:
        raise ValueError("Observer digest changed")
    # Compile the verified buffer, never reopen it for execution.
    exec(compile(source, str(path), "exec"),
         {"__name__": "__main__", "__file__": str(path), "PINNED_DIGEST": digest})


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("agentctl runtime rejected this bundle. Check daily doctor.", file=sys.stderr)
        print("{}")
