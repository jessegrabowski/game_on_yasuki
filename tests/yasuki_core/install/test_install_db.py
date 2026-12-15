import datetime
import subprocess
import sys
from pathlib import Path

import psycopg
import pytest

from yasuki_core.install import install_db
from yasuki_core.paths import PACKAGE_DIR


class DummyCursor:
    def __init__(self, tables_exist: bool = False):
        self.tables_exist = tables_exist
        self.executed: list[str] = []
        self.result = [(False,)]

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql, *args, **kwargs):
        self.executed.append(sql)
        if "SELECT EXISTS" in sql:
            self.result = [(self.tables_exist,)]

    def fetchone(self):
        return self.result[0]


class DummyConnection:
    def __init__(self, cursor: DummyCursor):
        self.cursor_instance = cursor
        self.closed = False
        self.autocommit = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.closed = True
        return False

    def cursor(self):
        return self.cursor_instance

    def commit(self):
        pass


class DummyImporter:
    def __init__(self):
        self.called = False

    def __call__(self, *args, **kwargs):
        self.called = True


def test_schema_exists_without_force_skips_schema_creation(monkeypatch):
    cur = DummyCursor(tables_exist=True)
    conn = DummyConnection(cur)
    monkeypatch.setattr(psycopg, "connect", lambda dsn, **kw: conn)

    cfg = install_db.InstallerConfig(
        dsn="fake",
        cards_path=Path("sets"),
        sets_path=Path("set_info.yaml"),
        documents_path=Path("documents"),
        images_path=Path("images"),
        schema_path=Path("schema.sql"),
        force=False,
        skip_sets=True,
        skip_cards=True,
    )

    applied_schema = False

    class TestInstaller(install_db.Installer):
        def _apply_schema(self, cursor):
            nonlocal applied_schema
            applied_schema = True

    installer = TestInstaller(cfg)
    with monkeypatch.context() as m:
        m.setattr(installer, "_validate_prerequisites", lambda: None)
        m.setattr(installer, "_validate_files", lambda: None)
        m.setattr(installer, "_ensure_database_exists", lambda: None)

        installer.run()

    assert not applied_schema


def test_force_drop_calls_reset(monkeypatch):
    cur = DummyCursor(tables_exist=True)
    conn = DummyConnection(cur)
    monkeypatch.setattr(psycopg, "connect", lambda dsn, **kw: conn)

    called_reset = False

    class TestInstaller(install_db.Installer):
        def _reset_schema(self, cursor):
            nonlocal called_reset
            called_reset = True
            super()._reset_schema(cursor)

        def _apply_schema(self, cursor):
            pass

    cfg = install_db.InstallerConfig(
        dsn="fake",
        cards_path=Path("sets"),
        sets_path=Path("set_info.yaml"),
        documents_path=Path("documents"),
        images_path=Path("images"),
        schema_path=Path("schema.sql"),
        force=True,
        skip_sets=True,
        skip_cards=True,
    )

    installer = TestInstaller(cfg)
    monkeypatch.setattr(installer, "_validate_prerequisites", lambda: None)
    monkeypatch.setattr(installer, "_validate_files", lambda: None)
    monkeypatch.setattr(installer, "_ensure_database_exists", lambda: None)

    installer.run()

    assert called_reset


def test_source_digest_tracks_contents_and_names_but_not_bytecode(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "cards.yaml").write_text("a")
    (tmp_path / "loader.py").write_text("b")
    sources = ("data", "loader.py")
    original = install_db.source_digest(tmp_path, sources)

    (tmp_path / "data" / "__pycache__").mkdir()
    (tmp_path / "data" / "__pycache__" / "loader.pyc").write_text("c")
    assert install_db.source_digest(tmp_path, sources) == original

    (tmp_path / "data" / "cards.yaml").write_text("changed")
    assert install_db.source_digest(tmp_path, sources) != original

    (tmp_path / "data" / "cards.yaml").write_text("a")
    (tmp_path / "data" / "cards.yaml").rename(tmp_path / "data" / "renamed.yaml")
    assert install_db.source_digest(tmp_path, sources) != original


def test_installer_sources_cover_every_core_module_the_installer_imports():
    imported = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, yasuki_core.install.install_db\n"
            "print('\\n'.join(m.__file__ for n, m in sys.modules.items()"
            " if n.startswith('yasuki_core') and m.__file__))",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    roots = [PACKAGE_DIR / source for source in install_db.INSTALLER_SOURCES]

    uncovered = [
        path
        for path in map(Path, imported)
        if not any(path == root or root in path.parents for root in roots)
    ]

    assert uncovered == []


# The committed documents name committed cards, so an install of a test's own cards leaves them out.
_NO_DOCUMENTS = ("--documents", "no_such_directory")


def _query(dsn: str, sql: str):
    with psycopg.connect(dsn) as conn:
        return conn.execute(sql).fetchall()


@pytest.mark.db
def test_if_changed_loads_once_skips_while_unchanged_and_rebuilds_on_a_new_digest(
    empty_database, monkeypatch
):
    monkeypatch.delenv("POSTGRES_RO_USER", raising=False)
    current = [(install_db.source_digest(PACKAGE_DIR, install_db.INSTALLER_SOURCES),)]
    marker = "SELECT to_regclass('marks_an_unrebuilt_schema') IS NOT NULL"

    assert install_db.main(["--dsn", empty_database, "--if-changed"]) == 0
    assert _query(empty_database, "SELECT count(*) > 0 FROM cards") == [(True,)]
    assert _query(empty_database, "SELECT source_digest FROM install_state") == current

    with psycopg.connect(empty_database, autocommit=True) as conn:
        conn.execute("CREATE TABLE marks_an_unrebuilt_schema ()")
    assert install_db.main(["--dsn", empty_database, "--if-changed"]) == 0
    assert _query(empty_database, marker) == [(True,)]

    with psycopg.connect(empty_database, autocommit=True) as conn:
        conn.execute("UPDATE install_state SET source_digest = 'from an older release'")
    assert install_db.main(["--dsn", empty_database, "--if-changed"]) == 0
    assert _query(empty_database, marker) == [(False,)]
    assert _query(empty_database, "SELECT source_digest FROM install_state") == current


@pytest.mark.db
def test_a_rebuild_that_fails_mid_load_leaves_the_previous_data(
    empty_database, monkeypatch, tmp_path
):
    monkeypatch.delenv("POSTGRES_RO_USER", raising=False)
    assert install_db.main(["--dsn", empty_database]) == 0
    before = _query(empty_database, "SELECT count(*) FROM cards")
    (tmp_path / "imperial_edition.yaml").write_text(
        "set: Imperial Edition\ncards:\n- title: Not A Card\n  types: [Nonsense]\n"
    )

    with pytest.raises(psycopg.errors.InvalidTextRepresentation):
        install_db.main(
            ["--dsn", empty_database, "--force", "--cards", str(tmp_path), *_NO_DOCUMENTS]
        )

    assert _query(empty_database, "SELECT count(*) FROM cards") == before


@pytest.mark.db
def test_a_document_file_amends_the_cards_it_names(empty_database, monkeypatch, tmp_path):
    monkeypatch.delenv("POSTGRES_RO_USER", raising=False)
    cards, documents = tmp_path / "sets", tmp_path / "documents"
    cards.mkdir()
    documents.mkdir()
    (cards / "imperial_edition.yaml").write_text(
        "set: Imperial Edition\n"
        "cards:\n"
        "- title: Iron Mine\n"
        "  text: old wording\n"
        "  types: [Holding]\n"
    )
    (documents / "july_errata.yaml").write_text(
        "title: July Errata\n"
        "issuer: The Rules Team\n"
        "date: 2026-07-01\n"
        "url: https://example.com/july-errata\n"
        "entries:\n"
        "- card: iron_mine\n"
        "  printing: imperial_edition\n"
        "  text: new wording\n"
    )
    arguments = ["--dsn", empty_database, "--cards", str(cards), "--documents", str(documents)]

    assert install_db.main(arguments) == 0

    assert _query(
        empty_database, "SELECT document_id, title, issuer, effective_date, url FROM documents"
    ) == [
        (
            "july_errata",
            "July Errata",
            "The Rules Team",
            datetime.date(2026, 7, 1),
            "https://example.com/july-errata",
        )
    ]
    assert _query(
        empty_database,
        "SELECT revision_index, document_id, rules_text FROM card_revisions ORDER BY revision_index",
    ) == [(0, None, "old wording"), (1, "july_errata", "new wording")]
    assert _query(empty_database, "SELECT rules_text FROM cards") == [("new wording",)]


@pytest.mark.db
def test_a_document_naming_an_unknown_card_stops_the_install(empty_database, monkeypatch, tmp_path):
    monkeypatch.delenv("POSTGRES_RO_USER", raising=False)
    cards, documents = tmp_path / "sets", tmp_path / "documents"
    cards.mkdir()
    documents.mkdir()
    (cards / "imperial_edition.yaml").write_text(
        "set: Imperial Edition\ncards:\n- title: Iron Mine\n  types: [Holding]\n"
    )
    (documents / "july_errata.yaml").write_text(
        "title: July Errata\n"
        "issuer: The Rules Team\n"
        "date: 2026-07-01\n"
        "entries:\n"
        "- card: iron_mien\n"
        "  printing: imperial_edition\n"
        "  text: new wording\n"
    )
    arguments = ["--dsn", empty_database, "--cards", str(cards), "--documents", str(documents)]

    with pytest.raises(ValueError, match="unknown card ids"):
        install_db.main(arguments)

    assert _query(empty_database, "SELECT to_regclass('cards') IS NULL") == [(True,)]


@pytest.mark.parametrize("skip", ["--skip-sets", "--skip-cards"])
def test_if_changed_refuses_to_skip_part_of_the_rebuild(skip):
    with pytest.raises(SystemExit):
        install_db.parse_args(["--if-changed", skip])


@pytest.mark.db
def test_each_printing_is_stored_as_its_own_entry_states_it(empty_database, monkeypatch, tmp_path):
    monkeypatch.delenv("POSTGRES_RO_USER", raising=False)
    (tmp_path / "imperial_edition.yaml").write_text(
        "set: Imperial Edition\n"
        "cards:\n"
        "- title: Iron Mine\n"
        "  text: old wording\n"
        "  gold_cost: 2\n"
        "  gold_production: '2*'\n"
        "  is_unique: true\n"
        "  story: a story\n"
        "  notes: a note\n"
        "  errata_text: a ruling\n"
        "  types: [Holding]\n"
        "  decks: [Dynasty]\n"
        "  clans: [Crab]\n"
        "  keywords: [Mine, Iron]\n"
        "  legality: [Clan Wars (Imperial)]\n"
    )
    (tmp_path / "emerald_edition.yaml").write_text(
        "set: Emerald Edition\n"
        "cards:\n"
        "- title: Iron Mine\n"
        "  text: new wording\n"
        "  gold_cost: 3\n"
        "  types: [Holding]\n"
        "  keywords: [Mine]\n"
        "  legality: [Clan Wars (Imperial), Hidden Emperor (Jade)]\n"
    )

    arguments = ["--dsn", empty_database, "--cards", str(tmp_path), *_NO_DOCUMENTS]

    assert install_db.main(arguments) == 0

    print_rows = _query(
        empty_database,
        "SELECT printing_id, title, entry_text, gold_cost, gold_production, is_unique, story, "
        "notes, errata_text, extra FROM prints ORDER BY gold_cost",
    )
    assert print_rows == [
        (
            "imperial_edition",
            "Iron Mine",
            "old wording",
            2,
            None,
            True,
            "a story",
            "a note",
            "a ruling",
            {"gold_production_raw": "2*"},
        ),
        ("emerald_edition", "Iron Mine", "new wording", 3, None, False, None, None, None, {}),
    ]
    listed = """
        SELECT p.printing_id, array_agg({column}::text ORDER BY {column}::text)
        FROM prints p JOIN {table} USING (print_id) GROUP BY p.printing_id ORDER BY p.printing_id
    """
    assert _query(empty_database, listed.format(table="print_keywords", column="keyword")) == [
        ("emerald_edition", ["Mine"]),
        ("imperial_edition", ["Iron", "Mine"]),
    ]
    assert _query(
        empty_database, listed.format(table="print_legalities", column="format_name")
    ) == [
        ("emerald_edition", ["Clan Wars (Imperial)", "Hidden Emperor (Jade)"]),
        ("imperial_edition", ["Clan Wars (Imperial)"]),
    ]
    assert _query(empty_database, listed.format(table="print_types", column="type")) == [
        ("emerald_edition", ["Holding"]),
        ("imperial_edition", ["Holding"]),
    ]
    assert _query(empty_database, listed.format(table="print_clans", column="clan")) == [
        ("imperial_edition", ["Crab"])
    ]
    assert _query(empty_database, listed.format(table="print_decks", column="deck")) == [
        ("imperial_edition", ["Dynasty"])
    ]


@pytest.mark.db
def test_each_format_a_card_is_legal_in_gets_its_own_state(empty_database, monkeypatch, tmp_path):
    monkeypatch.delenv("POSTGRES_RO_USER", raising=False)
    legality = "  legality: [Clan Wars (Imperial), Hidden Emperor (Jade)]\n"
    (tmp_path / "imperial_edition.yaml").write_text(
        "set: Imperial Edition\n"
        "cards:\n"
        "- title: Iron Mine\n"
        "  text: '<b>Political Open:</b> Bow a card.'\n"
        "  gold_cost: 2\n"
        "  types: [Holding]\n" + legality
    )
    (tmp_path / "jade_edition.yaml").write_text(
        "set: Jade Edition\n"
        "cards:\n"
        "- title: Iron Mine\n"
        "  text: '<b>Open:</b> Bow a card.'\n"
        "  gold_cost: 3\n"
        "  types: [Holding]\n" + legality
    )

    assert install_db.main(["--dsn", empty_database, "--cards", str(tmp_path), *_NO_DOCUMENTS]) == 0

    assert _query(
        empty_database,
        "SELECT format_name, printing_id, rules_text, gold_cost FROM card_states "
        "ORDER BY format_name",
    ) == [
        ("Clan Wars (Imperial)", "imperial_edition", "<b>Political Open:</b> Bow a card.", 2),
        ("Hidden Emperor (Jade)", "jade_edition", "<b>Open:</b> Bow a card.", 3),
    ]
    assert _query(
        empty_database,
        "SELECT format_name, position, keywords FROM card_abilities ORDER BY format_name",
    ) == [("Clan Wars (Imperial)", 0, ["Political"]), ("Hidden Emperor (Jade)", 0, [])]
    assert _query(
        empty_database, "SELECT format_name, keyword FROM card_state_inherited_keywords"
    ) == [("Clan Wars (Imperial)", "Political")]
