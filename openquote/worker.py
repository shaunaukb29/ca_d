"""Child process that runs the CAD kernel. Invoked by geometry.analyze_isolated().

Protocol: file bytes on stdin; one JSON object on the *original* stdout.
OpenCascade writes diagnostics to fd 1, so we point fd 1 at stderr and keep a
private handle on the real stdout for the result.
"""
import json
import os
import sys


def _limit_memory():
    try:
        import resource
        mb = int(os.environ.get("OPENQUOTE_MAX_MEM_MB", "3072"))
        resource.setrlimit(resource.RLIMIT_AS, (mb * 1024 * 1024, mb * 1024 * 1024))
    except Exception:  # not available on Windows/macOS: best effort only
        pass


def main() -> int:
    result_fd = os.dup(1)
    os.dup2(2, 1)
    _limit_memory()
    ext, unit = sys.argv[1], sys.argv[2]
    data = sys.stdin.buffer.read()
    from openquote.geometry import GeometryError, analyze

    try:
        out = {"geometry": analyze(data, "part" + ext, unit).to_dict()}
    except GeometryError as e:
        out = {"user_error": str(e)}
    except MemoryError:
        out = {"user_error": "This file needs more memory than the server allows. "
                             "Try a simpler export or contact the shop for a manual quote."}
    except Exception:
        import traceback
        traceback.print_exc()
        out = {"error": "internal"}
    with os.fdopen(result_fd, "w") as f:
        f.write(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
