import pytest

from funnel import cli, credentials


def test_parse_env_file_reads_keys_and_ignores_junk():
    parsed = credentials.parse_env_file(
        "\n".join(
            [
                "# a comment",
                "",
                "ANTHROPIC_API_KEY=sk-ant-real",
                'export QUOTED="spaced value"',
                "SINGLE='single'",
                "no-equals-sign-here",
                "  PADDED  =  padded  ",
            ]
        )
    )
    assert parsed == {
        "ANTHROPIC_API_KEY": "sk-ant-real",
        "QUOTED": "spaced value",
        "SINGLE": "single",
        "PADDED": "padded",
    }


def test_load_env_file_never_overrides_a_real_variable(tmp_path):
    path = tmp_path / ".env"
    path.write_text("ANTHROPIC_API_KEY=from-file\nOTHER=from-file\n")
    environ = {"ANTHROPIC_API_KEY": "from-shell"}

    read, loaded = credentials.load_env_file(path, environ=environ)

    assert read == path
    assert loaded == ["OTHER"]
    assert environ["ANTHROPIC_API_KEY"] == "from-shell"
    assert environ["OTHER"] == "from-file"


def test_load_env_file_is_a_no_op_when_the_file_is_absent(tmp_path):
    environ = {}
    assert credentials.load_env_file(tmp_path / "nope.env", environ=environ) == (None, [])
    assert environ == {}


@pytest.mark.parametrize("value", ["", "   ", "sk-ant-...", "changeme"])
def test_placeholder_and_empty_keys_do_not_count_as_configured(value):
    assert credentials.find_api_key({"ANTHROPIC_API_KEY": value}) == ("", "")


def test_find_api_key_falls_back_to_the_auth_token_variable():
    assert credentials.find_api_key({"ANTHROPIC_AUTH_TOKEN": "tok"}) == (
        credentials.ALT_ENV_VAR,
        "tok",
    )


def test_missing_key_message_names_the_placeholder_case():
    unset = credentials.missing_message({})
    placeholder = credentials.missing_message({"ANTHROPIC_API_KEY": "sk-ant-..."})
    assert "is unset" in unset
    assert "placeholder" in placeholder
    for message in (unset, placeholder):
        assert "--no-classify" in message  # always offer the no-key path
        assert "check-key" in message


def test_require_api_key_raises_with_the_actionable_message():
    with pytest.raises(credentials.MissingKeyError) as excinfo:
        credentials.require_api_key({})
    assert "ANTHROPIC_API_KEY" in str(excinfo.value)


def test_mask_never_shows_the_whole_key():
    key = "sk-ant-api03-abcdefghijklmnop"
    masked = credentials.mask(key)
    assert key not in masked
    assert masked.startswith("sk-ant-api0")
    assert masked.endswith("mnop")
    assert credentials.mask("short") == "…"
    assert credentials.mask("") == ""


def test_classify_refuses_before_crawling_when_no_key_is_configured(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.chdir(tmp_path)  # so no repo .env is picked up
    urls = tmp_path / "urls.txt"
    urls.write_text("https://example.com/\n")

    def explode(*args, **kwargs):  # pragma: no cover - must never run
        raise AssertionError("discovery ran despite a missing API key")

    monkeypatch.setattr("funnel.discovery.discover", explode)

    code = cli.main(["--env-file", str(tmp_path / "absent.env"), "classify",
                     "--urls-file", str(urls), "--out", str(tmp_path / "review.csv")])

    assert code == 2
    assert not (tmp_path / "review.csv").exists()


def test_check_key_reports_the_file_it_came_from(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("ANTHROPIC_API_KEY=sk-ant-api03-abcdefghijklmnop\n")

    assert cli.main(["--env-file", str(env_file), "check-key"]) == 0

    out = capsys.readouterr().out
    assert str(env_file) in out
    assert "sk-ant-api03-abcdefghijklmnop" not in out
    assert "Not verified" in out
