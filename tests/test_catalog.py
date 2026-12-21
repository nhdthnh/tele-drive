import pytest

from tgdrive.catalog import Catalog


@pytest.fixture
def cat(tmp_path):
    return Catalog(tmp_path / "c.db")


def _ready(cat, folder_id, name, parts=()):
    f = cat.create_file(folder_id, name, 1, "x", False)
    for i, mid in enumerate(parts):
        cat.add_part(f.id, i, mid, 1)
    cat.mark_ready(f.id)
    return cat.get_file(f.id)


def test_duplicate_name_gets_suffix(cat):
    a = _ready(cat, None, "báo cáo.pdf")
    b = _ready(cat, None, "báo cáo.pdf")
    c = _ready(cat, None, "báo cáo.pdf")
    assert a.name == "báo cáo.pdf"
    assert b.name == "báo cáo (1).pdf"
    assert c.name == "báo cáo (2).pdf"


def test_duplicate_folder_name_rejected(cat):
    cat.create_folder("Ảnh", None)
    with pytest.raises(ValueError):
        cat.create_folder("Ảnh", None)


def test_list_hides_uploading(cat):
    f = cat.create_file(None, "a.txt", 1, "x", False)
    _, files = cat.list_folder(None)
    assert files == []
    assert [s.id for s in cat.stale_uploads()] == [f.id]
    cat.mark_ready(f.id)
    _, files = cat.list_folder(None)
    assert [x.name for x in files] == ["a.txt"]
    assert cat.stale_uploads() == []


def test_move_folder_into_descendant_rejected(cat):
    a = cat.create_folder("A", None)
    b = cat.create_folder("B", a.id)
    with pytest.raises(ValueError):
        cat.move_folder(a.id, b.id)
    with pytest.raises(ValueError):
        cat.move_folder(a.id, a.id)
    cat.move_folder(b.id, None)
    folders, _ = cat.list_folder(None)
    assert sorted(f.name for f in folders) == ["A", "B"]


def test_delete_folder_returns_all_message_ids(cat):
    a = cat.create_folder("A", None)
    b = cat.create_folder("B", a.id)
    _ready(cat, b.id, "x", parts=[10, 11])
    _ready(cat, a.id, "y", parts=[12])
    assert sorted(cat.delete_folder(a.id)) == [10, 11, 12]
    assert cat.list_folder(None) == ([], [])


def test_delete_file_returns_message_ids(cat):
    f = _ready(cat, None, "x", parts=[5, 6])
    assert sorted(cat.delete_file(f.id)) == [5, 6]
    assert cat.list_folder(None) == ([], [])


def test_rename_and_move_file(cat):
    a = cat.create_folder("A", None)
    f = _ready(cat, None, "x.txt")
    cat.rename_file(f.id, "y.txt")
    cat.move_file(f.id, a.id)
    _, files = cat.list_folder(a.id)
    assert [x.name for x in files] == ["y.txt"]


def test_search_case_insensitive(cat):
    _ready(cat, None, "Ảnh Tết.JPG")
    _ready(cat, None, "khác.txt")
    assert [f.name for f in cat.search("tết")] == ["Ảnh Tết.JPG"]


def test_folder_path(cat):
    a = cat.create_folder("A", None)
    b = cat.create_folder("B", a.id)
    assert [f.name for f in cat.folder_path(b.id)] == ["A", "B"]
    assert cat.folder_path(None) == []


def test_on_change_called(cat):
    calls = []
    cat.on_change = lambda: calls.append(1)
    cat.create_folder("A", None)
    cat.set_meta("k", "v")
    assert len(calls) == 2
    assert cat.get_meta("k") == "v"
    assert cat.get_meta("missing") is None


def test_backup_to_roundtrip(cat, tmp_path):
    cat.create_folder("Giữ lại", None)
    dest = tmp_path / "b.db"
    cat.backup_to(dest)
    other = Catalog(dest)
    folders, _ = other.list_folder(None)
    assert [f.name for f in folders] == ["Giữ lại"]
