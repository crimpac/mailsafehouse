from mailsafehouse.core.config import Settings
from mailsafehouse.jobs.tasks import build_app, run_backup_job


def test_build_app_is_reused_and_names_stay_stable() -> None:
    settings = Settings(database_url="postgresql+psycopg://u:p@localhost/db")  # type: ignore[arg-type]
    first = build_app(settings)
    assert build_app(settings) is first
    assert run_backup_job.name == "s365b:run_backup_job"
    assert set(first.tasks) >= {"s365b:run_backup_job", "s365b:scheduler_tick"}
