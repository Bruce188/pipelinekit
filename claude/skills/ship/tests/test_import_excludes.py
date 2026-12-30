"""Git exclusions in a fresh checkout taking over cloud records."""

from records_fixtures import Two


def test_missing_record_leaves_local_exclusions_alone(tmp_path):
    two = Two(tmp_path)
    exclude = two.home.root / ".git/info/exclude"
    before = exclude.read_bytes()
    two.refused("no record")
    assert exclude.read_bytes() == before


def test_project_negation_cannot_leave_imported_records_visible(tmp_path):
    two = Two(tmp_path)
    two.cloud.ready()
    two.export()
    (two.home.root / ".gitignore").write_text("!docs/uat/\n")
    exclude = two.home.root / ".git/info/exclude"
    before = exclude.read_bytes()
    done = two.home.ship("import")
    status = two.home.git("status", "--porcelain", "-uall", "--", "docs")
    assert not status
    assert done.returncode == 1
    assert "docs/uat" in done.stdout
    assert not two.home.records()
    assert exclude.read_bytes() == before
