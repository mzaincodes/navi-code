"""Shared test fixtures: a small multi-language sample project."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from navi_code.engine import NaviEngine

SAMPLE_FILES: dict[str, str] = {
    "app/models.py": '''\
        """Data models."""

        MAX_USERS = 100


        class User:
            """A user."""

            role = "member"

            def __init__(self, name: str) -> None:
                self.name = name

            def greet(self, greeting: str = "Hello") -> str:
                return f"{greeting}, {self.name}"


        class Admin(User):
            role = "admin"

            @property
            def is_admin(self) -> bool:
                return True
        ''',
    "app/services.py": """\
        from app.models import User


        class UserService:
            def __init__(self) -> None:
                self.users: list[User] = []

            def add(self, name: str) -> User:
                user = User(name)
                self.users.append(user)
                return user

            def greet_all(self) -> list[str]:
                # call User.greet for everyone; "User" in this comment must not count
                return [u.greet() for u in self.users]


        def make_service() -> UserService:
            return UserService()
        """,
    "web/client.ts": """\
        export const API_URL = "https://example.com";

        export interface Config {
          retries: number;
        }

        export class ApiClient {
          constructor(private config: Config) {}

          async fetchUser(id: number): Promise<string> {
            return `${API_URL}/users/${id}`;
          }
        }

        export function createClient(): ApiClient {
          return new ApiClient({ retries: 3 });
        }
        """,
    "web/main.ts": """\
        import { createClient } from "./client";

        const client = createClient();
        client.fetchUser(1);
        """,
    "README.md": "# Sample\n\nA sample project.\n",
    "node_modules/lib/index.js": "function ignoredLibrary() {}\n",
    "build/out.py": "def ignored_build(): pass\n",
}


def write_files(root: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(content), encoding="utf-8")


@pytest.fixture
def sample_root(tmp_path: Path) -> Path:
    root = tmp_path / "sample"
    root.mkdir()
    write_files(root, SAMPLE_FILES)
    return root


@pytest.fixture
def engine(sample_root: Path):
    # Language servers are disabled so results are the same on every machine (see test_lsp.py).
    (sample_root / ".navi-code").mkdir(exist_ok=True)
    (sample_root / ".navi-code" / "project.toml").write_text("[lsp]\nenabled = false\n", encoding="utf-8")
    eng = NaviEngine(sample_root)
    yield eng
    eng.close()
