from pathlib import Path

import pytest

from navi_code.config import ProjectConfig, config_path, write_template
from navi_code.errors import ConfigError


def test_defaults_without_file(tmp_path: Path) -> None:
    config = ProjectConfig.load(tmp_path)
    assert config.name == tmp_path.name
    assert config.lsp.enabled is True
    assert config.read_only is False
    assert config.max_answer_chars == 40_000


def test_template_loads_and_cannot_be_overwritten_by_accident(tmp_path: Path) -> None:
    path = write_template(tmp_path)
    assert path == config_path(tmp_path)
    config = ProjectConfig.load(tmp_path)
    assert config.name == tmp_path.name
    assert config.languages == []
    with pytest.raises(ConfigError, match="already exists"):
        write_template(tmp_path)
    write_template(tmp_path, overwrite=True)


def test_full_config(tmp_path: Path) -> None:
    (tmp_path / ".navi-code").mkdir()
    config_path(tmp_path).write_text(
        """
name = "demo"
languages = ["Python", "typescript"]
ignore = ["gen/"]
read_only = true
max_answer_chars = 1000
initial_prompt = "Use tabs."
[lsp]
enabled = false
timeout_seconds = 5
[lsp.servers]
python = ["pylsp"]
"""
    )
    config = ProjectConfig.load(tmp_path)
    assert config.name == "demo"
    assert config.languages == ["python", "typescript"]
    assert config.ignore == ["gen/"]
    assert config.read_only is True
    assert config.max_answer_chars == 1000
    assert config.lsp.enabled is False
    assert config.lsp.timeout_seconds == 5
    assert config.lsp.servers == {"python": ["pylsp"]}


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("read_only = 'yes'", "true or false"),
        ("languages = 'python'", "list of strings"),
        ("max_answer_chars = -5", "positive number"),
        ("encoding = 'no-such-encoding'", "unknown encoding"),
        ("[lsp.servers]\npython = []", "non-empty list"),
        ("name = ", "Cannot parse"),
    ],
)
def test_invalid_values_are_reported(tmp_path: Path, content: str, message: str) -> None:
    (tmp_path / ".navi-code").mkdir()
    config_path(tmp_path).write_text(content)
    with pytest.raises(ConfigError, match=message):
        ProjectConfig.load(tmp_path)
