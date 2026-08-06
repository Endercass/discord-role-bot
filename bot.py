import json
import os
import sys
from typing import Optional

import discord
from discord import app_commands

import db

CONFIG_PATH = os.getenv("ROLE_CONFIG", "config.json")
DEFAULTS = {
    "token": "PASTE_YOUR_BOT_TOKEN_HERE",
    "guild_id": 0,               
    "privileged_admins": True,   
    "max_roles_per_user": -1,    
    "gc_empty_roles": True,      
    "banner_top_n": 10,          
}


def load_config():
    if not os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "w") as f:
            json.dump(DEFAULTS, f, indent=2)
        sys.exit(f"Wrote a starter {CONFIG_PATH} -- put your bot token in it and rerun.")
    with open(CONFIG_PATH) as f:
        cfg = {**DEFAULTS, **json.load(f)} 
    if cfg["token"] == DEFAULTS["token"] or not cfg["token"]:
        sys.exit(f"Set a real token in {CONFIG_PATH}.")
    return cfg


CFG = load_config()

intents = discord.Intents.default()
intents.members = True
bot = discord.Client(intents=intents)
tree = app_commands.CommandTree(bot)


def creator_of(role_id: int) -> Optional[int]:
    return db.load()["roles"].get(str(role_id))


def remember(role_id: int, user_id: int) -> None:
    d = db.load()
    d["roles"][str(role_id)] = user_id
    db.save(d)


def forget(role_id: int) -> None:
    d = db.load()
    d["roles"].pop(str(role_id), None)
    db.save(d)


def find_role(role_id: int) -> Optional[discord.Role]:
    for g in bot.guilds:
        r = g.get_role(role_id)
        if r:
            return r
    return None


def managed_roles(guild: discord.Guild) -> list[discord.Role]:
    return [r for r in (guild.get_role(int(i)) for i in db.load()["roles"]) if r]


def can_manage(member: discord.Member, role_id: int, cfg=None) -> bool:
    cfg = cfg or CFG
    owner = creator_of(role_id)
    if owner is None:
        return False  
    if owner == member.id:
        return True
    return bool(cfg["privileged_admins"]) and member.guild_permissions.manage_roles



async def gc() -> None:
    d = db.load()
    roles = d["roles"]
    dirty = False
    for rid in list(roles):
        role = find_role(int(rid))
        if role is None:
            del roles[rid]
            dirty = True
        elif CFG["gc_empty_roles"] and not role.members:
            try:
                await role.delete(reason="unused self-service role")
                del roles[rid]
                dirty = True
            except discord.Forbidden:
                pass  
    if dirty:
        db.save(d)


COLOR_HELP = "hex like #ff0000, 0xff0000, or rgb(255,0,0)"


def parse_color(text: Optional[str]) -> Optional[discord.Colour]:
    return discord.Colour.from_str(text) if text else None 

def roles_overview_text(guild: discord.Guild, member: discord.Member) -> str:
    roles = managed_roles(guild)
    if not roles:
        return "No self-service roles yet -- try `/role create`."
    mine = {r.id for r in member.roles}
    lines = [f"{'x' if r.id in mine else ' '} {r.mention} - by <@{creator_of(r.id)}>"
             for r in sorted(roles, key=lambda r: r.name.lower())]
    return "\n".join(lines)[:2000]


def _role_options(guild: discord.Guild, member: discord.Member, *, held: bool) -> list[discord.SelectOption]:
    mine = {r.id for r in member.roles}
    roles = [r for r in managed_roles(guild) if (r.id in mine) == held]
    return [discord.SelectOption(label=r.name, value=str(r.id)) for r in roles[:25]]


def build_banner_embed(guild: discord.Guild) -> discord.Embed:
    roles = sorted(managed_roles(guild), key=lambda r: len(r.members), reverse=True)
    embed = discord.Embed(title="Self-service roles", colour=discord.Colour.blurple())
    if not roles:
        embed.description = "None yet -- make one with `/role create` or the button below."
    else:
        top_n = CFG["banner_top_n"]
        lines = [f"**{i}.** {r.mention} -- {len(r.members)} member{'' if len(r.members) == 1 else 's'}"
                 for i, r in enumerate(roles[:top_n], 1)]
        if len(roles) > top_n:
            lines.append(f"… and {len(roles) - top_n} more (`/list` for the full list)")
        embed.description = "\n".join(lines)
    embed.set_footer(text="Updated")
    embed.timestamp = discord.utils.utcnow()
    return embed


def banner_entry(guild_id: int) -> Optional[dict]:
    return db.load()["banners"].get(str(guild_id))


def set_banner_entry(guild_id: int, channel_id: int, message_id: int) -> None:
    d = db.load()
    d["banners"][str(guild_id)] = {"channel_id": channel_id, "message_id": message_id}
    db.save(d)


class CreateRoleModal(discord.ui.Modal, title="Create a role"):
    name = discord.ui.TextInput(label="Name", max_length=100)
    color = discord.ui.TextInput(label="Color (optional)", placeholder=COLOR_HELP, required=False, max_length=32)

    async def on_submit(self, inter: discord.Interaction):
        await _create_role(inter, self.name.value, self.color.value or None, hoist=False)


class _RoleSelect(discord.ui.Select):
    def __init__(self, options: list[discord.SelectOption], *, add: bool):
        super().__init__(placeholder=f"{'Add' if add else 'Remove'} which role?", options=options)
        self.add_ = add

    async def callback(self, inter: discord.Interaction):
        assert inter.guild and isinstance(inter.user, discord.Member)
        role = inter.guild.get_role(int(self.values[0]))
        if role is None:
            return await inter.response.send_message("That role is gone now.", ephemeral=True)
        try:
            if self.add_:
                await inter.user.add_roles(role, reason="panel: get a role")
            else:
                await inter.user.remove_roles(role, reason="panel: remove a role")
        except discord.Forbidden:
            return await inter.response.send_message(f"{role.mention} is above my own role.", ephemeral=True)
        await inter.response.send_message(f"{'Added' if self.add_ else 'Removed'} {role.mention}.", ephemeral=True)
        if not self.add_:
            await gc() 
        await sync_banner(inter.guild)


class _RoleSelectView(discord.ui.View):
    def __init__(self, options: list[discord.SelectOption], *, add: bool):
        super().__init__(timeout=60)
        self.add_item(_RoleSelect(options, add=add))


class BannerView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="List", style=discord.ButtonStyle.secondary, custom_id="panel:list")
    async def list_btn(self, inter: discord.Interaction, _button: discord.ui.Button):
        assert inter.guild and isinstance(inter.user, discord.Member)
        await inter.response.send_message(roles_overview_text(inter.guild, inter.user), ephemeral=True)

    @discord.ui.button(label="Get a role", style=discord.ButtonStyle.success, custom_id="panel:get")
    async def get_btn(self, inter: discord.Interaction, _button: discord.ui.Button):
        assert inter.guild and isinstance(inter.user, discord.Member)
        options = _role_options(inter.guild, inter.user, held=False)
        if not options:
            return await inter.response.send_message("You already have every role there is.", ephemeral=True)
        await inter.response.send_message("Pick a role to add:", view=_RoleSelectView(options, add=True),
                                           ephemeral=True)

    @discord.ui.button(label="Remove a role", style=discord.ButtonStyle.danger, custom_id="panel:remove")
    async def remove_btn(self, inter: discord.Interaction, _button: discord.ui.Button):
        assert inter.guild and isinstance(inter.user, discord.Member)
        options = _role_options(inter.guild, inter.user, held=True)
        if not options:
            return await inter.response.send_message("You don't have any self-service roles yet.", ephemeral=True)
        await inter.response.send_message("Pick a role to remove:", view=_RoleSelectView(options, add=False),
                                           ephemeral=True)

    @discord.ui.button(label="Create a role", style=discord.ButtonStyle.primary, custom_id="panel:create")
    async def create_btn(self, inter: discord.Interaction, _button: discord.ui.Button):
        await inter.response.send_modal(CreateRoleModal())


async def sync_banner(guild: discord.Guild, channel: Optional[discord.abc.Messageable] = None) -> None:
    entry = banner_entry(guild.id)
    embed = build_banner_embed(guild)
    if entry:
        dest = guild.get_channel(entry["channel_id"])
        if dest:
            try:
                msg = await dest.fetch_message(entry["message_id"])
                await msg.edit(embed=embed, view=BannerView())
                return
            except (discord.NotFound, discord.Forbidden):
                pass  
    target = channel or (guild.get_channel(entry["channel_id"]) if entry else None)
    if target is None:
        return 
    msg = await target.send(embed=embed, view=BannerView())
    set_banner_entry(guild.id, target.id, msg.id)


async def _create_role(inter: discord.Interaction, name: str, color: Optional[str], hoist: bool) -> None:
    assert inter.guild and isinstance(inter.user, discord.Member)
    cap = CFG["max_roles_per_user"]
    if cap > -1 and sum(1 for u in db.load()["roles"].values() if u == inter.user.id) >= cap:
        return await inter.response.send_message(f"You've hit your limit of {cap} roles.", ephemeral=True)
    try:
        colour = parse_color(color)
    except ValueError:
        return await inter.response.send_message(f"Bad color -- use {COLOR_HELP}.", ephemeral=True)
    try:
        role = await inter.guild.create_role(
            name=name, colour=colour or discord.Colour.default(), hoist=hoist,
            reason=f"self-service role by {inter.user}",
        )
        await inter.user.add_roles(role, reason="creator gets their role")
    except discord.Forbidden:
        return await inter.response.send_message(
            "I need Manage Roles, and my own role has to be above the ones I make.", ephemeral=True)
    remember(role.id, inter.user.id)
    await inter.response.send_message(f"Created and gave you {role.mention}.", ephemeral=True)
    await sync_banner(inter.guild)


group = app_commands.Group(name="role", description="Make and manage your own roles", guild_only=True)
tree.add_command(group)


@group.command(name="create", description="Create a role and give it to yourself")
@app_commands.describe(name="Role name", color=COLOR_HELP, hoist="Show separately in the member list")
async def role_create(inter: discord.Interaction, name: str, color: Optional[str] = None, hoist: bool = False):
    await _create_role(inter, name, color, hoist)


@group.command(name="edit", description="Change a role's name, color, or display setting")
@app_commands.describe(role="A role made through this bot", name="New name", color=COLOR_HELP,
                       hoist="Show separately in the member list")
async def role_edit(inter: discord.Interaction, role: discord.Role, name: Optional[str] = None,
                    color: Optional[str] = None, hoist: Optional[bool] = None):
    assert inter.guild and isinstance(inter.user, discord.Member)
    if creator_of(role.id) is None:
        return await inter.response.send_message(f"{role.mention} isn't managed by me.", ephemeral=True)
    if not can_manage(inter.user, role.id):
        return await inter.response.send_message("That's not your role.", ephemeral=True)
    try:
        colour = parse_color(color)
    except ValueError:
        return await inter.response.send_message(f"Bad color -- use {COLOR_HELP}.", ephemeral=True)
    changes = {k: v for k, v in (("name", name), ("colour", colour), ("hoist", hoist)) if v is not None}
    if not changes:
        return await inter.response.send_message("Nothing to change.", ephemeral=True)
    try:
        await role.edit(reason=f"edited by {inter.user}", **changes)
    except discord.Forbidden:
        return await inter.response.send_message(f"{role.mention} is above my own role.", ephemeral=True)
    await inter.response.send_message(f"Updated {role.mention}.", ephemeral=True)
    await sync_banner(inter.guild)


@group.command(name="delete", description="Delete a role you made")
async def role_delete(inter: discord.Interaction, role: discord.Role):
    assert inter.guild and isinstance(inter.user, discord.Member)
    if creator_of(role.id) is None:
        return await inter.response.send_message(f"{role.mention} isn't managed by me.", ephemeral=True)
    if not can_manage(inter.user, role.id):
        return await inter.response.send_message("That's not your role.", ephemeral=True)
    name = role.name
    try:
        await role.delete(reason=f"deleted by {inter.user}")
    except discord.Forbidden:
        return await inter.response.send_message(f"{role.mention} is above my own role.", ephemeral=True)
    forget(role.id)
    await inter.response.send_message(f"Deleted **{name}**.", ephemeral=True)
    await sync_banner(inter.guild)


@group.command(name="panel", description="Show or refresh the self-service roles panel in this channel")
async def role_panel(inter: discord.Interaction):
    assert inter.guild and isinstance(inter.channel, discord.abc.Messageable)
    await inter.response.send_message("Panel refreshed below.", ephemeral=True)
    await sync_banner(inter.guild, channel=inter.channel)


async def _suggest(inter: discord.Interaction, current: str, *, held: bool):
    assert inter.guild and isinstance(inter.user, discord.Member)
    mine = {r.id for r in inter.user.roles}
    hits = [r for r in managed_roles(inter.guild)
            if (r.id in mine) == held and current.lower() in r.name.lower()]
    return [app_commands.Choice(name=r.name, value=str(r.id)) for r in hits[:25]]


@tree.command(description="Give yourself one of the server's self-service roles")
@app_commands.guild_only()
async def giveme(inter: discord.Interaction, role: str):
    assert inter.guild and isinstance(inter.user, discord.Member)
    target = inter.guild.get_role(int(role)) if role.isdigit() else None
    if target is None or creator_of(target.id) is None:
        return await inter.response.send_message("Pick a role from the list.", ephemeral=True)
    try:
        await inter.user.add_roles(target, reason="/giveme")
    except discord.Forbidden:
        return await inter.response.send_message(f"{target.mention} is above my own role.", ephemeral=True)
    await inter.response.send_message(f"You now have {target.mention}.", ephemeral=True)
    await sync_banner(inter.guild)


@tree.command(description="Remove one of your self-service roles")
@app_commands.guild_only()
async def takeaway(inter: discord.Interaction, role: str):
    assert inter.guild and isinstance(inter.user, discord.Member)
    target = inter.guild.get_role(int(role)) if role.isdigit() else None
    if target is None or creator_of(target.id) is None:
        return await inter.response.send_message("Pick a role from the list.", ephemeral=True)
    name = target.name
    try:
        await inter.user.remove_roles(target, reason="/takeaway")
    except discord.Forbidden:
        return await inter.response.send_message(f"{target.mention} is above my own role.", ephemeral=True)
    await inter.response.send_message(f"Removed **{name}**.", ephemeral=True)
    await gc() 
    await sync_banner(inter.guild)


@giveme.autocomplete("role")
async def _giveme_options(inter: discord.Interaction, current: str):
    return await _suggest(inter, current, held=False)


@takeaway.autocomplete("role")
async def _takeaway_options(inter: discord.Interaction, current: str):
    return await _suggest(inter, current, held=True)


@tree.command(name="list", description="Show every self-service role and which ones you have")
@app_commands.guild_only()
async def list_roles(inter: discord.Interaction):
    assert inter.guild and isinstance(inter.user, discord.Member)
    await inter.response.send_message(roles_overview_text(inter.guild, inter.user), ephemeral=True)


@bot.event
async def on_ready():
    bot.add_view(BannerView())
    await gc()
    for guild in bot.guilds:
        await sync_banner(guild)

    gid = CFG["guild_id"]
    if gid:
        guild_obj = discord.Object(id=gid)
        tree.copy_global_to(guild=guild_obj)
        await tree.sync(guild=guild_obj)
    else:
        await tree.sync()
    print(f"ready as {bot.user} ({len(db.load()['roles'])} managed roles)")


@bot.event
async def on_member_remove(member: discord.Member):
    await gc()
    await sync_banner(member.guild)


if __name__ == "__main__":
    bot.run(CFG["token"])
