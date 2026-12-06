import os
import stat
from pathlib import Path

import pytest

from navi_code.config import ProjectConfig
from navi_code.errors import PathError
from navi_code.project import Project


def test_rejects_paths_outside_project(sample_root: Path) -> None:
    project = Project(sample_root)
    with pytest.raises(PathError, match="outside the project"):
        project.resolve("../elsewhere", must_exist=False)
    with pytest.raises(PathError, match="outside the project"):
        project.resolve("/etc/passwd")
    assert project.resolve(str(sample_root / "app" / "models.py")) == sample_root / "app" / "models.py"


def test_rejects_symlink_escaping_project(sample_root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "secret.txt"
    outside.write_text("secret")
    os.symlink(outside, sample_root / "link.txt")
    project = Project(sample_root)
    with pytest.raises(PathError, match="outside the project"):
        project.read_text("link.txt")
    assert "link.txt" not in list(project.iter_files())


def test_missing_path(sample_root: Path) -> None:
    with pytest.raises(PathError, match="does not exist"):
        Project(sample_root).resolve("nope.py")


def test_default_ignored_dirs(sample_root: Path) -> None:
    files = list(Project(sample_root).iter_files())
    assert "app/models.py" in files
    assert not any(f.startswith(("node_modules/", "build/")) for f in files)


def test_gitignore_root_and_nested(sample_root: Path) -> None:
    (sample_root / ".gitignore").write_text("*.log\nsecret/\n")
    (sample_root / "app" / ".gitignore").write_text("generated_*.py\n")
    (sample_root / "debug.log").write_text("x")
    (sample_root / "secret").mkdir()
    (sample_root / "secret" / "a.py").write_text("x = 1\n")
    (sample_root / "app" / "generated_x.py").write_text("x = 1\n")
    (sample_root / "generated_top.py").write_text("x = 1\n")  # nested rule must not apply at the root
    project = Project(sample_root)
    files = set(project.iter_files())
    assert "debug.log" not in files
    assert "secret/a.py" not in files
    assert "app/generated_x.py" not in files
    assert "generated_top.py" in files
    assert project.is_ignored("secret/a.py")
    assert project.is_ignored("app/generated_x.py")


def test_config_ignore_patterns(sample_root: Path) -> None:
    project = Project(sample_root, ProjectConfig(name="s", ignore=["web/"]))
    assert not any(f.startswith("web/") for f in project.iter_files())


def test_iter_files_single_file_and_folder(sample_root: Path) -> None:
    project = Project(sample_root)
    assert list(project.iter_files("app/models.py")) == ["app/models.py"]
    assert list(project.iter_files("app")) == ["app/models.py", "app/services.py"]


def test_list_dir_and_find_files(sample_root: Path) -> None:
    project = Project(sample_root)
    dirs, files = project.list_dir("")
    assert dirs == ["app", "web"]
    assert files == ["README.md"]
    dirs, files = project.list_dir("", recursive=True)
    assert "web/client.ts" in files
    assert project.find_files("*.ts") == ["web/client.ts", "web/main.ts"]
    assert project.find_files("app/*.py") == ["app/models.py", "app/services.py"]


def test_write_is_atomic_and_keeps_permissions(sample_root: Path) -> None:
    project = Project(sample_root)
    target = sample_root / "app" / "models.py"
    os.chmod(target, 0o640)
    project.write_text("app/models.py", "x = 1\n")
    assert target.read_text() == "x = 1\n"
    assert stat.S_IMODE(target.stat().st_mode) == 0o640
    assert not [p for p in target.parent.iterdir() if p.name.endswith(".navi-tmp")]


def test_write_creates_parent_folders(sample_root: Path) -> None:
    project = Project(sample_root)
    project.write_text("new/deep/file.txt", "hi")
    assert (sample_root / "new" / "deep" / "file.txt").read_text() == "hi"


def test_project_folder_must_exist(tmp_path: Path) -> None:
    with pytest.raises(PathError, match="does not exist"):
        Project(tmp_path / "missing")
