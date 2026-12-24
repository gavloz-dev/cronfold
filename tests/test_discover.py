"""Unit tests for schedule discovery across file formats."""

import pytest

from cronfold import CronfoldError, CronSyntaxError, Policy
from cronfold.discover import load_directory, load_specs


def test_load_json_list_and_object(tmp_path):
    p = tmp_path / "schedules.json"
    p.write_text(
        '[{"expression": "30 2 * * *", "timezone": "America/New_York", "label": "db"},'
        ' {"cron": "0 * * * *", "policy": {"gap": "shift", "fold": "both"}}]',
        encoding="utf-8",
    )
    specs = load_specs(p)
    assert len(specs) == 2
    assert specs[0].timezone == "America/New_York"
    assert specs[0].label == "db"
    assert specs[1].timezone == "UTC"
    assert specs[1].policy == Policy(gap="shift", fold="both")
    assert specs[0].source == f"{p}:1"


def test_load_json_wrapper_and_dom_dow_mode(tmp_path):
    p = tmp_path / "schedules.json"
    p.write_text('{"schedules": [{"schedule": "0 0 1 * 1", "dom_dow_mode": "and"}]}', encoding="utf-8")
    specs = load_specs(p)
    assert len(specs) == 1
    assert specs[0].dom_dow_mode == "and"


def test_load_crontab(tmp_path):
    p = tmp_path / "crontab"
    p.write_text(
        "# comment\nMAILTO=ops@example.com\n\n"
        "30 2 * * * /usr/bin/backup >> /var/log/backup.log\n"
        "@daily /usr/bin/report\n",
        encoding="utf-8",
    )
    specs = load_specs(p, timezone="Europe/Berlin")
    assert [s.expression for s in specs] == ["30 2 * * *", "@daily"]
    assert all(s.timezone == "Europe/Berlin" for s in specs)


def test_load_github_actions_yaml(tmp_path):
    p = tmp_path / "ci.yml"
    p.write_text(
        "name: CI\non:\n  schedule:\n    - cron: '30 2 * * *'\n"
        "    - cron: \"0 1 * * 1\"\n  workflow_dispatch:\n"
        "timezone: America/New_York\njobs:\n  build:\n    runs-on: ubuntu-latest\n",
        encoding="utf-8",
    )
    specs = load_specs(p, timezone="UTC")
    assert [s.expression for s in specs] == ["30 2 * * *", "0 1 * * 1"]
    assert all(s.timezone == "UTC" for s in specs)


def test_load_kubernetes_cronjob_yaml(tmp_path):
    p = tmp_path / "cronjob.yaml"
    p.write_text(
        "apiVersion: batch/v1\nkind: CronJob\nspec:\n"
        "  schedule: \"30 2 * * *\"\n  timeZone: Australia/Lord_Howe\n"
        "  jobTemplate:\n    spec:\n      template:\n        spec:\n          containers: []\n",
        encoding="utf-8",
    )
    specs = load_specs(p)
    assert len(specs) == 1
    assert specs[0].expression == "30 2 * * *"
    assert specs[0].timezone == "Australia/Lord_Howe"


def test_load_directory(tmp_path):
    wf = tmp_path / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "nightly.yml").write_text("on:\n  schedule:\n    - cron: '0 3 * * *'\n", encoding="utf-8")
    (tmp_path / "crontab").write_text("*/15 * * * * /bin/true\n", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("not a schedule\n", encoding="utf-8")
    specs = load_directory(tmp_path)
    assert len(specs) == 2


def test_yaml_unsupported_features_rejected(tmp_path):
    p = tmp_path / "anchors.yaml"
    p.write_text("spec:\n  schedule: &x '0 0 * * *'\n", encoding="utf-8")
    with pytest.raises(CronfoldError, match="anchors"):
        load_specs(p)
    p.write_text("spec:\n\tschedule: '0 0 * * *'\n", encoding="utf-8")
    with pytest.raises(CronfoldError, match="tabs"):
        load_specs(p)


def test_invalid_inputs(tmp_path):
    missing = tmp_path / "missing.json"
    with pytest.raises(CronfoldError, match="does not exist"):
        load_specs(missing)
    with pytest.raises(CronfoldError, match="does not exist"):
        load_directory(missing)

    bad = tmp_path / "bad.json"
    bad.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(CronfoldError, match="not an object"):
        load_specs(bad)
    bad.write_text("{oops", encoding="utf-8")
    with pytest.raises(CronfoldError, match="invalid JSON"):
        load_specs(bad)

    bad.write_text('[{"schedule": "not a cron"}]', encoding="utf-8")
    with pytest.raises(CronSyntaxError):
        load_specs(bad)

    bad_cron = tmp_path / "crontab.txt"
    bad_cron.write_text("not a crontab line\n", encoding="utf-8")
    with pytest.raises(CronSyntaxError):
        load_specs(bad_cron)
