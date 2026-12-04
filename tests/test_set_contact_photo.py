"""Tests for set_contact_photo: add, change and remove a contact's custom photo."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from telethon.tl import functions, types

from telegram_mcp import runtime
from telegram_mcp.tools import contacts

USER_ID = 4242
SOURCE_CHAT = "me"


class FakeClient:
    def __init__(self, messages=None):
        self.requests = []
        self.uploaded = []
        self.messages = messages or {}
        self.downloaded = []

    async def __call__(self, request):
        self.requests.append(request)
        return SimpleNamespace()

    async def upload_file(self, file, file_name=None):
        self.uploaded.append((file, file_name))
        name = file_name if file_name is not None else Path(file).name
        return SimpleNamespace(name=name)

    async def get_messages(self, entity, ids):
        return self.messages.get(ids)

    async def download_media(self, message, file=None):
        assert file is bytes
        self.downloaded.append(message)
        return b"image-bytes"


def _message(photo=None, document=None, media=None, noforwards=False):
    return SimpleNamespace(
        photo=photo,
        document=document,
        media=media or SimpleNamespace(),
        noforwards=noforwards,
    )


def _user(**flags):
    return types.User(id=USER_ID, first_name="Ann", access_hash=1, **flags)


@pytest.fixture
def setup(monkeypatch):
    def _install(entity=None, path_error=None, messages=None, chat=None):
        client = FakeClient(messages)
        monkeypatch.setattr(runtime, "clients", {"default": client})
        monkeypatch.setattr(contacts, "get_client", lambda account=None: client)

        async def connected(cl):
            return None

        async def fake_resolve(identifier, cl):
            if identifier == SOURCE_CHAT:
                return chat if chat is not None else SimpleNamespace(id=1, noforwards=False)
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
    # Saved as a personal photo, not suggested to the contact. Without an action
    # flag Telegram answers NEED_ACTION_MISSING.
    assert request.save is True
    assert not request.suggest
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
    [
        {},
        {"file_path": "ann.jpg", "remove": True},
        {"file_path": "ann.jpg", "from_chat_id": SOURCE_CHAT, "from_message_id": 5},
        {"from_chat_id": SOURCE_CHAT, "from_message_id": 5, "remove": True},
        {"from_chat_id": SOURCE_CHAT},
        {"from_message_id": 5},
    ],
    ids=["neither", "file+remove", "file+message", "message+remove", "chat-only", "id-only"],
)
async def test_requires_exactly_one_source(setup, kwargs):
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

    result = await contacts.set_contact_photo(user_id=USER_ID, file_path="me.jpg")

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
    assert {
        "user_id",
        "file_path",
        "from_chat_id",
        "from_message_id",
        "remove",
        "account",
    } <= set(properties)
    assert "ctx" not in properties
    assert tool.annotations.destructiveHint is True


@pytest.mark.asyncio
async def test_sets_a_custom_photo_from_a_photo_message(setup):
    message = _message(photo=SimpleNamespace(id=1))
    client = setup(messages={5: message})

    result = await contacts.set_contact_photo(
        user_id=USER_ID, from_chat_id=SOURCE_CHAT, from_message_id=5
    )

    assert client.downloaded == [message]
    assert client.uploaded == [(b"image-bytes", "photo.jpg")]
    (request,) = client.requests
    assert isinstance(request, functions.photos.UploadContactProfilePhotoRequest)
    assert request.user_id.id == USER_ID
    assert request.file.name == "photo.jpg"
    assert request.save is True
    assert not request.suggest
    assert "set from message 5 in chat me" in result


@pytest.mark.asyncio
async def test_from_message_never_touches_the_file_system(setup, monkeypatch):
    client = setup(messages={5: _message(photo=SimpleNamespace(id=1))})

    async def no_roots(**kwargs):
        raise AssertionError("from_message must not need allowed roots")

    monkeypatch.setattr(contacts, "_resolve_readable_file_path", no_roots)

    await contacts.set_contact_photo(user_id=USER_ID, from_chat_id=SOURCE_CHAT, from_message_id=5)

    assert len(client.requests) == 1


@pytest.mark.asyncio
async def test_accepts_an_image_sent_as_a_file(setup):
    document = SimpleNamespace(mime_type="image/png", size=1000)
    client = setup(messages={5: _message(document=document)})

    await contacts.set_contact_photo(user_id=USER_ID, from_chat_id=SOURCE_CHAT, from_message_id=5)

    assert client.uploaded == [(b"image-bytes", "photo.png")]
    assert len(client.requests) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "messages, expected",
    [
        ({}, "not found"),
        ({5: _message()}, "no photo"),
        ({5: _message(document=SimpleNamespace(mime_type="application/pdf"))}, "no photo"),
        (
            {5: _message(document=SimpleNamespace(mime_type="image/jpeg", size=10**9))},
            "too large",
        ),
        ({5: _message(photo=SimpleNamespace(id=1), noforwards=True)}, "restricted"),
        (
            {5: _message(photo=SimpleNamespace(id=1), media=SimpleNamespace(ttl_seconds=10))},
            "restricted",
        ),
    ],
    ids=["missing", "no-media", "not-image", "too-large", "protected", "self-destructing"],
)
async def test_refuses_unusable_source_messages(setup, messages, expected):
    client = setup(messages=messages)

    result = await contacts.set_contact_photo(
        user_id=USER_ID, from_chat_id=SOURCE_CHAT, from_message_id=5
    )

    assert expected in result
    assert client.requests == []
    assert client.uploaded == []


@pytest.mark.asyncio
async def test_refuses_a_protected_source_chat(setup):
    client = setup(
        messages={5: _message(photo=SimpleNamespace(id=1))},
        chat=SimpleNamespace(id=1, noforwards=True),
    )

    result = await contacts.set_contact_photo(
        user_id=USER_ID, from_chat_id=SOURCE_CHAT, from_message_id=5
    )

    assert "restricted" in result
    assert client.requests == []
