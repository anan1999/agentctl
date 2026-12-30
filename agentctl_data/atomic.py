"""Guard local metadata writes against concurrent edits and brief Windows locks."""
import os
import time


def replace_checked(temp, target, original):
    for attempt in range(4):
        if target.is_symlink() or (target.read_bytes() if target.exists() else None) != original:
            raise ValueError("File changed during installation or update")
        try:
            os.replace(temp, target)
            return
        except PermissionError as exc:
            if attempt == 3 or getattr(exc, "winerror", None) not in (5, 32):
                raise
            time.sleep(0.05 * (attempt + 1))
