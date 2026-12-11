"""A minimal module used to test the core without Microsoft 365."""

from collections.abc import AsyncIterator

from pydantic import BaseModel

from mailsafehouse.modules.sdk import (
    BackupModule,
    Checkpoint,
    ItemTypeInfo,
    ItemVersion,
    ModuleContext,
    ProtectedObject,
    SyncState,
)


class FakeConfig(BaseModel):
    include_archive: bool = False


class FakeModule(BackupModule):
    id = "fake"
    display_name = "Fake workload"
    description = "Test module"
    version = "1.0.0"
    config_model = FakeConfig

    def required_permissions(self, config: BaseModel, *, restore: bool) -> set[str]:
        perms = {"User.Read.All"}
        if restore:
            perms.add("Files.ReadWrite.All")
        if isinstance(config, FakeConfig) and config.include_archive:
            perms.add("Mail.Read")
        return perms

    async def discover(self, ctx: ModuleContext) -> AsyncIterator[ProtectedObject]:
        for n in range(2):
            yield ProtectedObject("box", f"id-{n}", f"Box {n}")

    async def backup(
        self, ctx: ModuleContext, obj: ProtectedObject, state: SyncState
    ) -> AsyncIterator[ItemVersion | Checkpoint]:
        start = int(state.data.get("next", 0))
        for n in range(start, start + 3):
            yield ItemVersion(f"item-{n}", "thing", f"Thing {n}", content=f"data {n}".encode())
        yield Checkpoint(SyncState({"next": start + 3}))

    def item_types(self) -> list[ItemTypeInfo]:
        return [ItemTypeInfo("thing", "Thing")]


class OtherModule(FakeModule):
    id = "other"
    display_name = "Other workload"

    def required_permissions(self, config: BaseModel, *, restore: bool) -> set[str]:
        return {"User.Read.All", "Sites.Read.All"}
