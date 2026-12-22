"""Stands in for the ``docker`` command (put on PATH by the integration tests).

``inspect`` answers with the state in $FAKE_DOCKER_STATE. ``run`` carries out the
two things the tool uses it for, on the mounted folder: SQL through the ``sqlite3``
shell, and deleting poster files."""

import os
import subprocess
import sys

args = sys.argv[1:]
if args[0] == "inspect":
    state = os.environ["FAKE_DOCKER_STATE"]
    if not state:
        sys.exit("no such container")
    print(state)
elif args[0] == "run":
    host, mount = args[args.index("-v") + 1].rsplit(":", 1)
    entrypoint = args[args.index("--entrypoint") + 1]
    if entrypoint == "/bin/sh":
        assert args[-1] == "xargs -0 rm -f", args
        for name in filter(None, sys.stdin.read().split("\0")):
            assert name.startswith(mount + "/") and ".." not in name, name
            os.remove(host + name[len(mount) :])
    else:
        assert args[-1].startswith(mount + "/"), args
        database = host + args[-1][len(mount) :]
        sys.exit(subprocess.run(["sqlite3", database]).returncode)
else:
    sys.exit(f"fake docker: unexpected {args}")
