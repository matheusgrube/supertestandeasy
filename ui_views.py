"""Components V2 persistent dashboard UI (discord.py >= 2.6)."""

from typing import Optional

import discord
from discord import ui

from game import GameEngine
from game_data import RECIPES, RESOURCES


class _GatherButton(ui.Button):
    def __init__(self, engine: GameEngine, resource_id: str, meta: dict) -> None:
        super().__init__(
            style=discord.ButtonStyle.primary,
            label=f"Gather {meta['name']}",
            emoji=str(meta.get("emoji") or "\u26cf"),
            custom_id=f"game:gather:{resource_id}",
        )
        self.engine = engine
        self.resource_id = resource_id

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("Use this dashboard inside a server!", ephemeral=True)
            return
        result = self.engine.gather(interaction.guild_id, interaction.user.id, self.resource_id)
        await interaction.response.send_message(result.message, ephemeral=True)
        if result.ok and interaction.message is not None:
            try:
                await interaction.message.edit(view=DashboardView(self.engine, interaction.guild_id))
            except discord.HTTPException:
                pass


class _GatherSelect(ui.Select):
    def __init__(self, engine: GameEngine) -> None:
        options = [
            discord.SelectOption(
                label=str(meta["name"]),
                value=rid,
                emoji=str(meta.get("emoji") or "\u26cf"),
            )
            for rid, meta in RESOURCES.items()
        ]
        super().__init__(
            placeholder="Choose a resource to gather…",
            min_values=1,
            max_values=1,
            options=options[:25],
            custom_id="game:gather:select",
        )
        self.engine = engine

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("Use this dashboard inside a server!", ephemeral=True)
            return
        result = self.engine.gather(interaction.guild_id, interaction.user.id, self.values[0])
        await interaction.response.send_message(result.message, ephemeral=True)
        if result.ok and interaction.message is not None:
            try:
                await interaction.message.edit(view=DashboardView(self.engine, interaction.guild_id))
            except discord.HTTPException:
                pass


class _CraftButton(ui.Button):
    def __init__(self, engine: GameEngine, recipe_id: str, meta: dict) -> None:
        super().__init__(
            style=discord.ButtonStyle.success,
            label=f"Craft {meta['name']}",
            emoji=str(meta.get("emoji") or "\U0001f528"),
            custom_id=f"game:craft:{recipe_id}",
        )
        self.engine = engine
        self.recipe_id = recipe_id

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("Use this dashboard inside a server!", ephemeral=True)
            return
        result = self.engine.craft(interaction.guild_id, interaction.user.id, self.recipe_id)
        await interaction.response.send_message(result.message, ephemeral=True)
        if result.ok and interaction.message is not None:
            try:
                await interaction.message.edit(view=DashboardView(self.engine, interaction.guild_id))
            except discord.HTTPException:
                pass


class _CraftSelect(ui.Select):
    def __init__(self, engine: GameEngine) -> None:
        options = [
            discord.SelectOption(
                label=str(meta["name"]),
                value=rid,
                description=str(meta.get("description", ""))[:100],
                emoji=str(meta.get("emoji") or "\U0001f528"),
            )
            for rid, meta in RECIPES.items()
        ]
        super().__init__(
            placeholder="Choose an item to craft…",
            min_values=1,
            max_values=1,
            options=options[:25],
            custom_id="game:craft:select",
        )
        self.engine = engine

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("Use this dashboard inside a server!", ephemeral=True)
            return
        result = self.engine.craft(interaction.guild_id, interaction.user.id, self.values[0])
        await interaction.response.send_message(result.message, ephemeral=True)
        if result.ok and interaction.message is not None:
            try:
                await interaction.message.edit(view=DashboardView(self.engine, interaction.guild_id))
            except discord.HTTPException:
                pass


class _DumpButton(ui.Button):
    def __init__(self, engine: GameEngine) -> None:
        super().__init__(
            style=discord.ButtonStyle.secondary,
            label="Dump",
            emoji="\U0001f4e6",
            custom_id="game:dump",
        )
        self.engine = engine

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("Use this dashboard inside a server!", ephemeral=True)
            return
        result = self.engine.dump(interaction.guild_id, interaction.user.id)
        await interaction.response.send_message(result.message, ephemeral=True)
        if result.ok and interaction.message is not None:
            try:
                await interaction.message.edit(view=DashboardView(self.engine, interaction.guild_id))
            except discord.HTTPException:
                pass


class _ReflectButton(ui.Button):
    def __init__(self, engine: GameEngine) -> None:
        super().__init__(
            style=discord.ButtonStyle.secondary,
            label="Reflect",
            emoji="\U0001f4a1",
            custom_id="game:reflect",
        )
        self.engine = engine

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("Use this dashboard inside a server!", ephemeral=True)
            return
        result = self.engine.reflect(interaction.guild_id, interaction.user.id)
        await interaction.response.send_message(result.message, ephemeral=True)
        if result.ok and interaction.message is not None:
            try:
                await interaction.message.edit(view=DashboardView(self.engine, interaction.guild_id))
            except discord.HTTPException:
                pass


class _CharButton(ui.Button):
    def __init__(self, engine: GameEngine) -> None:
        super().__init__(
            style=discord.ButtonStyle.secondary,
            label="My Character",
            emoji="\U0001f464",
            custom_id="game:char",
        )
        self.engine = engine

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("Use this dashboard inside a server!", ephemeral=True)
            return
        summary = self.engine.format_character_summary(interaction.guild_id, interaction.user.id)
        await interaction.response.send_message(summary, ephemeral=True)


class _RefreshButton(ui.Button):
    def __init__(self, engine: GameEngine) -> None:
        super().__init__(
            style=discord.ButtonStyle.secondary,
            label="Refresh",
            emoji="\U0001f504",
            custom_id="game:refresh",
        )
        self.engine = engine

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("Use this dashboard inside a server!", ephemeral=True)
            return
        await interaction.response.edit_message(view=DashboardView(self.engine, interaction.guild_id))


class DashboardView(ui.LayoutView):
    """Persistent Components V2 panel for playing directly in place.

    Register once at startup via `bot.add_view(DashboardView(engine))` (with
    `guild_id=None`). Every interactive element uses a static `custom_id` so
    interactions keep working across bot restarts.
    """

    def __init__(self, engine: GameEngine, guild_id: Optional[int] = None) -> None:
        super().__init__(timeout=None)
        self.engine = engine

        children = [
            ui.Section(
                ui.TextDisplay(engine.get_dashboard_markdown(guild_id)),
                accessory=_RefreshButton(engine),
            ),
            ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small),
        ]

        # Gather controls scale automatically with game_data.RESOURCES.
        if len(RESOURCES) <= 5:
            gather_row = ui.ActionRow(
                *[_GatherButton(engine, rid, meta) for rid, meta in RESOURCES.items()]
            )
        else:
            gather_row = ui.ActionRow(_GatherSelect(engine))
        children.append(gather_row)

        # Action / village row: Dump, Reflect, My Character, plus inline craft buttons when <= 2 recipes.
        action_buttons = [
            _DumpButton(engine),
            _ReflectButton(engine),
            _CharButton(engine),
        ]
        if len(RECIPES) <= 2:
            action_buttons.extend(
                _CraftButton(engine, rid, meta) for rid, meta in RECIPES.items()
            )
            children.append(ui.ActionRow(*action_buttons))
        else:
            children.append(ui.ActionRow(*action_buttons))
            children.append(ui.ActionRow(_CraftSelect(engine)))

        self.add_item(ui.Container(*children, accent_colour=0x5865F2))
