from pathlib import Path

CI = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"


def test_ci_migrates_postgres_both_ways() -> None:
    text = CI.read_text()
    job = text[text.index("\n  postgres:\n") : text.index("\n  frontend:\n")]
    for expected in (
        "image: postgres:16",
        "DATABASE_URL: postgresql+psycopg://",
        "uv sync --all-extras",
        "alembic upgrade head",
        "alembic downgrade base",
        "alembic check",
        "POSTGRES_DB: notify_test",
        "DATABASE_URL: postgresql+psycopg://notify:notify@localhost:5432/notify_test",
        "uv run pytest -q",
        "TEST_DATABASE_URL: postgresql+psycopg://notify:notify@localhost:5432/notify_test",
    ):
        assert expected in job
