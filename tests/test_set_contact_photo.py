"""Tests for set_contact_photo: add, change and remove a contact's custom photo."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from telethon.tl import functions, types

from telegram_mcp import runtime
from telegram_mcp.tools import contacts

USER_ID = 4242


class FakeClient:
    def __init__(self):
        self.requests = []
        self.uploaded = []

    async def __call__(self, request):
        self.requests.append(request)
        return SimpleNamespace()

    async def upload_file(self, path):
        self.uploaded.append(path)
        return SimpleNamespace(name=Path(path).name)


def _user(**flags):
    return types.User(id=USER_ID, first_name="Ann", access_hash=1, **flags)


@pytest.fixture
def setup(monkeypatch):
    def _install(entity=None, path_error=None):
        client = FakeClient()
        monkeypatch.setattr(runtime, "clients", {"default": client})
        monkeypatch.setattr(contacts, "get_client", lambda account=None: client)

        async def connected(cl):
            return None

        async def fake_resolve(identifier, cl):
            return entity if entity is not None else _user()

        async def fake_readable_path(raw_path, ctx, tool_name):
            assert tool_name == "set_contact_photo"
            if path_error:
                return None, path_error
            return Path(raw_path), None

        monkeypatch.setattr(contacts, "ensure_connected", connected)
        monkeypatch.setattr(contacts, "resolve_entity", fake_resolve)
        monkeypatch.setattr(contacts, "_resolve_readable_file_path", fake_readable_path)
        return client

    return _install


@pytest.mark.asyncio
async def test_sets_a_custom_photo_from_a_file(setup):
    client = setup()

    result = await contacts.set_contact_photo(user_id=USER_ID, file_path="ann.jpg")

    (request,) = client.requests
    assert isinstance(request, functions.photos.UploadContactProfilePhotoRequest)
    assert request.user_id.id == USER_ID
    assert request.file.name == "ann.jpg"
    # Neither suggesting the photo to the contact nor removing the custom one.
    assert not request.suggest
    assert not request.save
    assert "set from ann.jpg" in result


@pytest.mark.asyncio
async def test_remove_clears_the_custom_photo_without_uploading(setup):
    client = setup()

    result = await contacts.set_contact_photo(user_id=USER_ID, remove=True)

    (request,) = client.requests
    assert isinstance(request, functions.photos.UploadContactProfilePhotoRequest)
    assert request.save is True
    assert request.file is None
    assert not request.suggest
    assert client.uploaded == []
    assert "removed" in result


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kwargs",
    [{}, {"file_path": "ann.jpg", "remove": True}],
    ids=["neither", "both"],
)
async def test_requires_exactly_one_of_file_path_or_remove(setup, kwargs):
    client = setup()

    result = await contacts.set_contact_photo(user_id=USER_ID, **kwargs)

    assert result.startswith("Error:")
    assert client.requests == []


@pytest.mark.asyncio
async def test_refuses_non_user_entities(setup):
    channel = types.Channel(id=777, title="News", photo=types.ChatPhotoEmpty(), date=None)
    client = setup(entity=channel)

    result = await contacts.set_contact_photo(user_id=-1000000000777, remove=True)

    assert "not a user" in result
    assert client.requests == []


@pytest.mark.asyncio
async def test_refuses_self_and_points_at_set_profile_photo(setup):
    client = setup(entity=_user(is_self=True))

    result = await contacts.set_contact_photo(user_id="me", file_path="me.jpg")

    assert "set_profile_photo" in result
    assert client.requests == []


@pytest.mark.asyncio
async def test_path_errors_are_returned_and_nothing_is_uploaded(setup):
    client = setup(path_error="Path is outside allowed roots.")

    result = await contacts.set_contact_photo(user_id=USER_ID, file_path="/etc/passwd")

    assert result == "Path is outside allowed roots."
    assert client.requests == []
    assert client.uploaded == []


def test_extension_allowlist_and_size_limit_are_registered():
    assert runtime.EXTENSION_ALLOWLISTS["set_contact_photo"] == {".jpg", ".jpeg", ".png", ".webp"}
    assert runtime.MAX_FILE_BYTES["set_contact_photo"] == 50 * 1024 * 1024


def test_tool_is_registered_with_photo_and_remove_parameters():
    tool = runtime.mcp._tool_manager.get_tool("set_contact_photo")

    assert tool is not None
    properties = tool.parameters["properties"]
    assert {"user_id", "file_path", "remove", "account"} <= set(properties)
    assert "ctx" not in properties
    assert tool.annotations.destructiveHint is True
