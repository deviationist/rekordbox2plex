class CommandFailed(Exception):
    """The command refused to run, or didn't do all it was asked to.

    The message is shown to the user and the program exits with status 1, so a
    script or timer that runs it can tell."""
