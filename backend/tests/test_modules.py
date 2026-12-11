from importlib.metadata import EntryPoint

import pytest

from mailsafehouse.modules import registry as registry_mod
from mailsafehouse.modules.registry import ModuleRegistry, RegistryError
from mailsafehouse.modules.sdk import ItemTypeInfo, SyncState
from mailsafehouse.modules.testing import assert_module_contract
from tests.fake_module import FakeConfig, FakeModule, OtherModule


def test_fake_module_passes_contract() -> None:
    assert_module_contract(FakeModule)


def test_every_installed_module_passes_contract() -> None:
    for module in ModuleRegistry.from_entry_points():
        assert_module_contract(type(module))


def test_permission_union_explains_sources() -> None:
    reg = ModuleRegistry.from_classes([FakeModule, OtherModule])
    perms = reg.required_permissions(
        {"fake": FakeConfig(include_archive=True), "other": FakeConfig()}, restore=False
    )
    assert perms == {
        "User.Read.All": {"fake", "other"},
        "Mail.Read": {"fake"},
        "Sites.Read.All": {"other"},
    }


def test_disabled_module_permissions_not_requested() -> None:
    reg = ModuleRegistry.from_classes([FakeModule, OtherModule])
    perms = reg.required_permissions({"fake": FakeConfig()}, restore=False)
    assert "Sites.Read.All" not in perms


def test_duplicate_ids_rejected() -> None:
    with pytest.raises(RegistryError, match="duplicate"):
        ModuleRegistry.from_classes([FakeModule, FakeModule])


def test_invalid_id_rejected() -> None:
    class Bad(FakeModule):
        id = "Bad-Name"

    with pytest.raises(RegistryError, match="invalid module id"):
        ModuleRegistry.from_classes([Bad])


def test_config_without_defaults_rejected() -> None:
    from pydantic import BaseModel

    class NeedsValue(BaseModel):
        tenant_url: str

    class Bad(FakeModule):
        id = "bad"
        config_model = NeedsValue

    with pytest.raises(RegistryError, match="defaults"):
        ModuleRegistry.from_classes([Bad])


def test_contract_rejects_write_permission_for_backup() -> None:
    class Writes(FakeModule):
        id = "writes"

        def required_permissions(self, config, *, restore):  # type: ignore[no-untyped-def]
            return {"Mail.ReadWrite"}

    with pytest.raises(AssertionError, match="read-only"):
        assert_module_contract(Writes)


def test_contract_rejects_duplicate_item_types() -> None:
    class Dup(FakeModule):
        id = "dup"

        def item_types(self):  # type: ignore[no-untyped-def]
            return [ItemTypeInfo("a", "A"), ItemTypeInfo("a", "A again")]

    with pytest.raises(AssertionError, match="duplicate"):
        assert_module_contract(Dup)


def _fake_entry_points(eps: list[EntryPoint]):  # type: ignore[no-untyped-def]
    return lambda group: [e for e in eps if e.group == group]


def test_allow_list_and_broken_module(monkeypatch: pytest.MonkeyPatch) -> None:
    eps = [
        EntryPoint("fake", "tests.fake_module:FakeModule", "mailsafehouse.modules"),
        EntryPoint("other", "tests.fake_module:OtherModule", "mailsafehouse.modules"),
        EntryPoint("broken", "tests.does_not_exist:Nope", "mailsafehouse.modules"),
    ]
    monkeypatch.setattr(registry_mod, "entry_points", _fake_entry_points(eps))

    assert ModuleRegistry.from_entry_points().ids() == ["fake", "other"]  # broken skipped
    assert ModuleRegistry.from_entry_points(["other"]).ids() == ["other"]


def test_entry_point_name_must_match_id(monkeypatch: pytest.MonkeyPatch) -> None:
    eps = [EntryPoint("renamed", "tests.fake_module:FakeModule", "mailsafehouse.modules")]
    monkeypatch.setattr(registry_mod, "entry_points", _fake_entry_points(eps))
    assert ModuleRegistry.from_entry_points().ids() == []


async def test_fake_backup_resumes_from_state() -> None:
    mod = FakeModule()
    out = [r async for r in mod.backup(None, None, SyncState({"next": 3}))]  # type: ignore[arg-type]
    assert [r.item_key for r in out[:-1]] == ["item-3", "item-4", "item-5"]  # type: ignore[union-attr]
    assert out[-1].state.data == {"next": 6}  # type: ignore[union-attr]
