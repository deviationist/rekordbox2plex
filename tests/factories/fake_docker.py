"""Stands in for the ``docker`` command (put on PATH by the integration tests).

``container inspect`` answers with the state in $FAKE_DOCKER_STATE (or "absent", or
"broken" for a docker that doesn't work); ``ps`` lists one other container if
$FAKE_DOCKER_OTHER_MOUNT, the folder it has mounted, is set. ``run`` carries out the
two things the tool uses it for, on the mounted folder: SQL through the ``sqlite3``
shell, and deleting poster files."""

import os
import subprocess
import sys

args = sys.argv[1:]
state = os.environ["FAKE_DOCKER_STATE"]
if state == "broken":
    sys.exit("Cannot connect to the Docker daemon")
if args[:2] == ["container", "inspect"]:
    if args[-1] == "other-id":
        print("/other\t" + os.environ["FAKE_DOCKER_OTHER_MOUNT"])
    elif state == "absent":
        sys.exit(f"Error response from daemon: No such container: {args[-1]}")
    else:
        print(state)
elif args[0] == "ps":
    if "FAKE_DOCKER_OTHER_MOUNT" in os.environ:
        print("other-id")
elif args[0] == "run":
    assert args[args.index("--network") + 1] == "none", args
    assert args[args.index("--pull") + 1] == "never", args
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
