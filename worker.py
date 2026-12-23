"""Discord bot entry point: slash commands, Components V2 dashboard, and tasks."""

import os
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

from db import GameDB
from game import GameEngine
from game_data import GAME_CONFIG, RECIPES, RESOURCES
from ui_views import DashboardView


class VillageBot(commands.Bot):
    def __init__(self, db_path: str = "discord_bot.db") -> None:
        intents = discord.Intents.default()
        intents.members = True
        super().__init__(command_prefix="!", intents=intents)

        self.db = GameDB(db_path)
        self.engine = GameEngine(self.db)

    async def setup_hook(self) -> None:
        # Register persistent Components V2 dashboard view so buttons survive restarts.
        self.add_view(DashboardView(self.engine))
        await self.tree.sync()

    async def on_ready(self) -> None:
        print(f"Logged in as {self.user} (ID: {self.user.id})")
        print("------")
        if not age_increment_task.is_running():
            age_increment_task.start()
        if not actions_reset_task.is_running():
            actions_reset_task.start()
        if not death_check_task.is_running():
            death_check_task.start()

    async def close(self) -> None:
        self.db.checkpoint()
        self.db.close()
        await super().close()


bot = VillageBot()


async def _is_admin_owner(user: discord.abc.User) -> bool:
    return user.id == GAME_CONFIG["OWNER_ID"] or await bot.is_owner(user)


# ---- Background tasks ----


@tasks.loop(hours=24)
async def age_increment_task() -> None:
    bot.engine.run_age_increment()


@tasks.loop(hours=24)
async def actions_reset_task() -> None:
    bot.engine.run_actions_reset()


@tasks.loop(hours=24)
async def death_check_task() -> None:
    deaths = bot.engine.run_death_checks()
    for user_id, char_name, age in deaths:
        try:
            user = bot.get_user(user_id) or await bot.fetch_user(user_id)
            if user:
                await user.send(
                    f"Your character '{char_name}' has died at the age of {age}."
                )
        except (discord.Forbidden, discord.HTTPException):
            pass


@age_increment_task.before_loop
async def before_age_increment_task() -> None:
    await bot.wait_until_ready()


@actions_reset_task.before_loop
async def before_actions_reset_task() -> None:
    await bot.wait_until_ready()


@death_check_task.before_loop
async def before_death_check_task() -> None:
    await bot.wait_until_ready()


# ---- Slash commands ----


@bot.tree.command(name="dashboard", description="Post the persistent interactive village dashboard.")
@app_commands.guild_only()
async def dashboard_cmd(interaction: discord.Interaction) -> None:
    await interaction.response.send_message(view=DashboardView(bot.engine, interaction.guild_id))


@bot.tree.command(name="world_create", description="Create the world for this server.")
@app_commands.guild_only()
async def world_create_cmd(interaction: discord.Interaction, name: str) -> None:
    result = bot.engine.create_world(interaction.guild_id, name)
    await interaction.response.send_message(result.message, ephemeral=not result.ok)


@bot.tree.command(name="char_create", description="Create your character in this server's world.")
@app_commands.guild_only()
async def char_create_cmd(interaction: discord.Interaction, name: str) -> None:
    result = bot.engine.create_character(interaction.guild_id, interaction.user.id, name)
    await interaction.response.send_message(result.message, ephemeral=True)


@bot.tree.command(name="char", description="View your character's stats and skills.")
@app_commands.guild_only()
async def char_cmd(interaction: discord.Interaction) -> None:
    summary = bot.engine.format_character_summary(interaction.guild_id, interaction.user.id)
    await interaction.response.send_message(summary, ephemeral=True)


@bot.tree.command(name="inventory", description="View your personal inventory.")
@app_commands.guild_only()
async def inventory_cmd(interaction: discord.Interaction) -> None:
    text = bot.engine.format_inventory(interaction.guild_id, interaction.user.id)
    await interaction.response.send_message(text, ephemeral=True)


@bot.tree.command(name="village_create", description="Found a new village and join it.")
@app_commands.guild_only()
async def village_create_cmd(interaction: discord.Interaction, name: str) -> None:
    result = bot.engine.create_village(interaction.guild_id, interaction.user.id, name)
    await interaction.response.send_message(result.message, ephemeral=not result.ok)


@bot.tree.command(name="village_join", description="Join an existing village.")
@app_commands.guild_only()
async def village_join_cmd(interaction: discord.Interaction, name: str) -> None:
    result = bot.engine.join_village(interaction.guild_id, interaction.user.id, name)
    await interaction.response.send_message(result.message, ephemeral=not result.ok)


@bot.tree.command(name="village_inventory", description="View your village's inventory and technologies.")
@app_commands.guild_only()
async def village_inventory_cmd(interaction: discord.Interaction) -> None:
    text = bot.engine.format_village_inventory(interaction.guild_id, interaction.user.id)
    await interaction.response.send_message(text, ephemeral=True)


@bot.tree.command(name="gather", description="Gather a resource.")
@app_commands.guild_only()
@app_commands.choices(
    resource=[
        app_commands.Choice(name=str(meta["name"]), value=rid)
        for rid, meta in RESOURCES.items()
    ]
)
async def gather_cmd(interaction: discord.Interaction, resource: app_commands.Choice[str]) -> None:
    result = bot.engine.gather(interaction.guild_id, interaction.user.id, resource.value)
    await interaction.response.send_message(result.message, ephemeral=True)


@bot.tree.command(name="dump", description="Dump all items from your inventory into your village.")
@app_commands.guild_only()
async def dump_cmd(interaction: discord.Interaction) -> None:
    result = bot.engine.dump(interaction.guild_id, interaction.user.id)
    await interaction.response.send_message(result.message, ephemeral=True)


@bot.tree.command(name="craft", description="Craft an item using your village's resources.")
@app_commands.guild_only()
@app_commands.choices(
    recipe=[
        app_commands.Choice(name=str(meta["name"]), value=rid)
        for rid, meta in RECIPES.items()
    ]
)
async def craft_cmd(interaction: discord.Interaction, recipe: app_commands.Choice[str]) -> None:
    result = bot.engine.craft(interaction.guild_id, interaction.user.id, recipe.value)
    await interaction.response.send_message(result.message, ephemeral=True)


@bot.tree.command(name="reflect", description="Spend an action reflecting to discover a new technology.")
@app_commands.guild_only()
async def reflect_cmd(interaction: discord.Interaction, tech: Optional[str] = None) -> None:
    result = bot.engine.reflect(interaction.guild_id, interaction.user.id, tech)
    await interaction.response.send_message(result.message, ephemeral=True)


@bot.tree.command(name="save", description="Checkpoint SQLite (state already auto-saves on every action).")
async def save_cmd(interaction: discord.Interaction) -> None:
    if not await _is_admin_owner(interaction.user):
        await interaction.response.send_message("You don't have permission to save data.", ephemeral=True)
        return
    bot.db.checkpoint()
    await interaction.response.send_message(
        "Database checkpointed! (All actions already commit to SQLite automatically.)",
        ephemeral=True,
    )


@bot.tree.command(name="close", description="Checkpoint the database and shut down the bot.")
async def close_cmd(interaction: discord.Interaction) -> None:
    if not await _is_admin_owner(interaction.user):
        await interaction.response.send_message("You don't have permission to close the bot.", ephemeral=True)
        return
    await interaction.response.send_message("Checkpointing and closing the bot...", ephemeral=True)
    await bot.close()


if __name__ == "__main__":
    token = os.environ.get("BOT_TOKEN")
    if not token:
        raise RuntimeError("BOT_TOKEN environment variable is not set.")
    bot.run(token)
