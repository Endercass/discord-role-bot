"""One check: the permission gate, all four cases. Run: python test_bot.py"""
import json
import os
import tempfile

tmp = tempfile.mkdtemp()
os.environ["ROLE_DB"] = os.path.join(tmp, "roles.json")
os.environ["ROLE_CONFIG"] = os.path.join(tmp, "config.json")
with open(os.environ["ROLE_CONFIG"], "w") as f:
    json.dump({"token": "fake-for-tests"}, f)

import bot  # noqa: E402  (imports after env is pointed at the temp dir)


class FakeMember:
    def __init__(self, uid, manage_roles=False):
        self.id = uid
        self.guild_permissions = type("P", (), {"manage_roles": manage_roles})()


OWNER, ADMIN, RANDOM = FakeMember(1), FakeMember(2, True), FakeMember(3)
ON, OFF = {"privileged_admins": True}, {"privileged_admins": False}

bot.remember(role_id=100, user_id=OWNER.id)

assert bot.can_manage(OWNER, 100, ON), "creator may manage their own role"
assert bot.can_manage(OWNER, 100, OFF), "creator may manage their own role, privilege mode off"
assert bot.can_manage(ADMIN, 100, ON), "admin may manage others' roles when privilege mode is on"
assert not bot.can_manage(ADMIN, 100, OFF), "privilege mode off means creator only"
assert not bot.can_manage(RANDOM, 100, ON), "randoms may not manage others' roles"
assert not bot.can_manage(OWNER, 999, ON), "roles made outside the bot are never manageable"

bot.forget(100)
assert not bot.can_manage(OWNER, 100, ON), "forgotten role is no longer manageable"
assert bot.creator_of(100) is None

print("perms ok")


# --- gc: it deletes real roles, so pin the three outcomes -------------------

class FakeRole:
    def __init__(self, rid, members):
        self.id, self.members, self.deleted = rid, members, False
        self.mention = f"<@&{rid}>"

    async def delete(self, reason=None):
        self.deleted = True


def fake_guilds(*roles):
    # Client.guilds is read-only, so stub the lookup instead; find_role itself is a 5-line scan.
    present = {r.id: r for r in roles}
    bot.find_role = present.get


def test_gc():
    import asyncio
    kept, empty = FakeRole(200, [OWNER]), FakeRole(201, [])
    fake_guilds(kept, empty)  # 300 exists in no guild -> stale entry
    for rid in (200, 201, 300):
        bot.remember(rid, OWNER.id)

    asyncio.run(bot.gc())
    left = bot.db.load()["roles"]
    assert not kept.deleted and "200" in left, "a role someone holds must survive"
    assert empty.deleted and "201" not in left, "an unheld role gets collected"
    assert "300" not in left, "db entry for a role deleted in Discord gets pruned"

    bot.CFG["gc_empty_roles"] = False
    spared = FakeRole(202, [])
    fake_guilds(spared)
    bot.remember(202, OWNER.id)
    asyncio.run(bot.gc())
    assert not spared.deleted and "202" in bot.db.load()["roles"], "gc_empty_roles=False spares empty roles"
    print("gc ok")


test_gc()


# --- banner: ranking/ellipsis text, and edit-vs-send-once semantics ---------

class FakeGuild:
    def __init__(self, gid, roles=(), channels=()):
        self.id = gid
        self._roles = {r.id: r for r in roles}
        self._channels = {c.id: c for c in channels}

    def get_role(self, rid):
        return self._roles.get(rid)

    def get_channel(self, cid):
        return self._channels.get(cid)


class FakeMessage:
    def __init__(self, mid):
        self.id = mid
        self.edits = []

    async def edit(self, **kw):
        self.edits.append(kw)


class _FakeHTTPResponse:
    status, reason = 404, "Not Found"


class FakeChannel:
    def __init__(self, cid):
        self.id = cid
        self.sent = []
        self._messages = {}

    async def send(self, **kw):
        msg = FakeMessage(mid=1000 + len(self.sent))
        self.sent.append(msg)
        self._messages[msg.id] = msg
        return msg

    async def fetch_message(self, mid):
        if mid not in self._messages:
            raise bot.discord.NotFound(_FakeHTTPResponse(), "unknown message")
        return self._messages[mid]


def test_build_banner_embed():
    guild = FakeGuild(1, roles=[FakeRole(1, [OWNER]), FakeRole(2, [OWNER, ADMIN]), FakeRole(3, [])])
    for rid in (1, 2, 3):
        bot.remember(rid, OWNER.id)
    bot.CFG["banner_top_n"] = 2

    desc = bot.build_banner_embed(guild).description
    assert desc.index("<@&2>") < desc.index("<@&1>"), "ranked by member count, most first"
    assert "and 1 more" in desc, "roles past top_n collapse into an ellipsis line"
    assert "<@&3>" not in desc, "the truncated role itself doesn't appear"

    bot.CFG["banner_top_n"] = 10
    for rid in (1, 2, 3):
        bot.forget(rid)
    print("banner embed ok")


def test_sync_banner():
    import asyncio
    role = FakeRole(400, [OWNER])
    bot.remember(400, OWNER.id)
    channel = FakeChannel(cid=77)
    guild = FakeGuild(2, roles=[role], channels=[channel])

    asyncio.run(bot.sync_banner(guild, channel=channel))
    assert len(channel.sent) == 1, "no message on record yet -> send the first one"
    first = channel.sent[0]
    assert bot.banner_entry(guild.id) == {"channel_id": 77, "message_id": first.id}

    asyncio.run(bot.sync_banner(guild))  # automatic trigger, no channel given
    assert len(channel.sent) == 1 and len(first.edits) == 1, "message still there -> edit it, don't resend"

    del channel._messages[first.id]  # simulate someone deleting the panel message
    asyncio.run(bot.sync_banner(guild))
    assert len(channel.sent) == 2, "old message gone -> falls back to sending a new one"
    assert bot.banner_entry(guild.id)["message_id"] == channel.sent[1].id

    bot.forget(400)
    print("sync_banner ok")


test_build_banner_embed()
test_sync_banner()
