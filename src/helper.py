"""Root helper, run through pkexec. Only touches /usr/local/share and /etc/icon-override.

  helper.py apply <desktop-id> <svg|png> <both|launcher|shell>  (icon bytes on stdin)
  helper.py restore <desktop-id>

It never opens a path chosen by the caller.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import core  # noqa: E402


def main(argv):
    os.umask(0o022)
    try:
        if len(argv) == 4 and argv[0] == "apply":
            data = sys.stdin.buffer.read(core.MAX_ICON_BYTES + 1)
            core.apply_with_mode(core.system_scope(), argv[1], data, argv[2], argv[3])
        elif len(argv) == 2 and argv[0] == "restore":
            core.restore_all(core.system_scope(), argv[1])
        else:
            print("usage: apply <id> <svg|png> <both|launcher|shell> | restore <id>", file=sys.stderr)
            return 2
    except (core.OverrideError, OSError) as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
