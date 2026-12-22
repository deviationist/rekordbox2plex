"""Nothing from the machine reaches a program started through ``cli``."""

PRINT_ENV = "import os; print(sorted(k for k, v in os.environ.items() if 'leak' in v))"


def test_the_machines_variables_do_not_reach_the_program(cli):
    assert cli.python(PRINT_ENV).stdout == "[]\n"


def test_a_dotenv_file_is_not_loaded(cli):
    (cli.root / ".env").write_text("PLEX_URL=http://leak\n")
    code = f"import dotenv; dotenv.load_dotenv({str(cli.root / '.env')!r}); {PRINT_ENV}"
    assert cli.python(code).stdout == "[]\n"
    del cli.env["PYTHON_DOTENV_DISABLED"]  # the test would notice
    assert cli.python(code).stdout == "['PLEX_URL']\n"


def test_without_settings_the_program_stops(cli):
    run = cli("playlists")
    assert run.returncode == 1
    assert "REKORDBOX_MASTERDB_PATH missing" in run.stderr
