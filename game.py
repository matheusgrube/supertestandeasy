"""Core data-driven game engine (Discord-independent and unit-testable)."""

from dataclasses import dataclass, field
import random
from typing import Any, Dict, List, Optional, Tuple

from db import GameDB
from game_data import (
    GAME_CONFIG,
    MORTALITY_RATES,
    MORTALITY_RATE_100_PLUS,
    RECIPES,
    RESOURCES,
    SKILLS,
    TECHS,
    xp_for_next_level,
)


def calculate_death_chance(age: int, health: int) -> float:
    """Return daily death probability as a percentage in [0.0, 100.0]."""
    if health <= 0:
        return 100.0

    base_rate = MORTALITY_RATE_100_PLUS
    for max_age, rate in MORTALITY_RATES:
        if age <= max_age:
            base_rate = rate
            break

    return min(100.0, base_rate / (health * 10.0))


@dataclass
class ActionResult:
    ok: bool
    message: str
    leveled_up: bool = False
    discovered: Optional[str] = None
    data: Dict[str, Any] = field(default_factory=dict)


class GameEngine:
    def __init__(self, db: GameDB, rng: Optional[random.Random] = None) -> None:
        self.db = db
        self.rng = rng or random.Random()

    def _check_character_in_guild(self, guild_id: int, user_id: int) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        ch = self.db.get_character(user_id)
        if ch is None:
            return None, "You don't have a character! Create one with `/char_create`."
        if ch["guild_id"] != guild_id:
            return None, "Your character belongs to a different server."
        return ch, None

    # ---- World & character creation ----

    def create_world(self, guild_id: int, name: str) -> ActionResult:
        if self.db.get_world(guild_id) is not None:
            return ActionResult(False, "A world already exists in this server!")

        hectares = GAME_CONFIG["WORLD_HECTARES"]
        tile_trees = [
            self.rng.randint(GAME_CONFIG["TREES_MIN"], GAME_CONFIG["TREES_MAX"])
            for _ in range(hectares)
        ]
        self.db.create_world(guild_id, name, tile_trees)
        return ActionResult(
            True,
            f"World '{name}' created with {hectares} hectares "
            f"({sum(tile_trees):,} total trees)!",
        )

    def create_character(self, guild_id: int, user_id: int, name: str) -> ActionResult:
        if self.db.get_world(guild_id) is None:
            return ActionResult(
                False, "A world must be created in this server before creating a character!"
            )
        if self.db.get_character(user_id) is not None:
            return ActionResult(False, "You already have a character!")

        self.db.create_character(
            user_id=user_id,
            guild_id=guild_id,
            name=name,
            health=GAME_CONFIG["STARTING_HEALTH"],
            age=GAME_CONFIG["STARTING_AGE"],
            actions=GAME_CONFIG["MAX_ACTIONS"],
        )
        return ActionResult(
            True,
            f"Character '{name}' created with {GAME_CONFIG['STARTING_HEALTH']} health, "
            f"age {GAME_CONFIG['STARTING_AGE']}, an empty inventory, and "
            f"{GAME_CONFIG['MAX_ACTIONS']} actions per day!",
        )

    # ---- Villages ----

    def create_village(self, guild_id: int, user_id: int, name: str) -> ActionResult:
        if self.db.get_world(guild_id) is None:
            return ActionResult(
                False, "A world must be created in this server before creating a village!"
            )
        _, err = self._check_character_in_guild(guild_id, user_id)
        if err:
            return ActionResult(False, err)
        if self.db.get_player_village(guild_id, user_id) is not None:
            return ActionResult(False, "You are already a member of a village!")
        if self.db.get_village_by_name(guild_id, name) is not None:
            return ActionResult(False, "A village with this name already exists in this server!")

        self.db.create_village(guild_id, name, user_id)
        return ActionResult(True, f"Village '{name}' created and you have joined it!")

    def join_village(self, guild_id: int, user_id: int, name: str) -> ActionResult:
        if self.db.get_world(guild_id) is None:
            return ActionResult(
                False, "A world must be created in this server before joining a village!"
            )
        _, err = self._check_character_in_guild(guild_id, user_id)
        if err:
            return ActionResult(False, err)

        existing = self.db.get_player_village(guild_id, user_id)
        if existing is not None:
            if existing["name"] == name:
                return ActionResult(False, f"You are already a member of '{name}'!")
            return ActionResult(False, f"You are already a member of '{existing['name']}'!")

        village = self.db.get_village_by_name(guild_id, name)
        if village is None:
            return ActionResult(False, "This village does not exist in this server!")

        self.db.join_village(village["id"], user_id)
        return ActionResult(True, f"You have joined the village '{name}'!")

    # ---- Generic data-driven actions ----

    def gather(self, guild_id: int, user_id: int, resource_id: str) -> ActionResult:
        resource = RESOURCES.get(resource_id)
        if resource is None:
            return ActionResult(False, f"Unknown resource '{resource_id}'.")

        if self.db.get_world(guild_id) is None:
            return ActionResult(False, "A world must be created in this server first!")

        ch, err = self._check_character_in_guild(guild_id, user_id)
        if err:
            return ActionResult(False, err)

        action_cost = int(resource["action_cost"])
        if ch["actions"] < action_cost:
            return ActionResult(False, "You don't have enough actions!")

        cap = GAME_CONFIG["INVENTORY_CAP"]
        inv = self.db.get_character_inventory(user_id)
        remaining = cap - sum(inv.values())
        if remaining <= 0:
            return ActionResult(False, f"Your inventory is full ({cap}/{cap})! Dump items at your village first.")

        required_tool = resource.get("required_tool")
        if required_tool:
            village = self.db.get_player_village(guild_id, user_id)
            if village is None:
                return ActionResult(
                    False,
                    f"You must join a village with a '{required_tool}' to gather {resource['name'].lower()}!",
                )
            v_inv = self.db.get_village_inventory(village["id"])
            if v_inv.get(str(required_tool), 0) < 1:
                return ActionResult(
                    False,
                    f"Your village doesn't have a '{required_tool}' in the inventory!",
                )

        tile_index: Optional[int] = None
        if resource.get("world_pool") == "trees":
            tiles = self.db.get_nonempty_tree_tiles(guild_id)
            if not tiles:
                return ActionResult(False, "There are no trees left in the world!")
            tile_index = self.rng.choice(tiles)

        skill_id = str(resource["skill"])
        skill_meta = SKILLS[skill_id]
        skill = self.db.get_skill(user_id, skill_id)

        raw_yield = int(resource["base_yield"]) * skill["level"]
        amount = min(raw_yield, remaining)

        # Pure integer proficiency & XP (no float drift!).
        new_prof = skill["proficiency"] + 1
        new_xp = skill["xp"] + 1
        new_level = skill["level"]
        leveled_up = False
        needed_xp = xp_for_next_level(new_level)
        if new_xp >= needed_xp:
            new_level += 1
            new_xp = 0
            leveled_up = True

        self.db.apply_gather(
            user_id=user_id,
            guild_id=guild_id,
            resource_item=resource_id,
            amount=amount,
            skill_id=skill_id,
            new_level=new_level,
            new_xp=new_xp,
            new_proficiency=new_prof,
            action_cost=action_cost,
            tree_tile_index=tile_index,
        )

        msg = (
            f"{resource['emoji']} You {resource['verb']} **{amount} {resource_id}**, "
            f"gained **+1 {skill_meta['name']} proficiency** ({new_prof}/{GAME_CONFIG['PROFICIENCY_CAP']}), "
            f"and **+1 XP**! (Actions left: {ch['actions'] - action_cost}, "
            f"Bag: {sum(inv.values()) + amount}/{cap})"
        )
        if leveled_up:
            msg += f"\n\U0001f389 Your **{skill_meta['name']}** level increased to **{new_level}**!"

        return ActionResult(
            True,
            msg,
            leveled_up=leveled_up,
            data={"resource": resource_id, "amount": amount, "proficiency": new_prof, "level": new_level},
        )

    def dump(self, guild_id: int, user_id: int) -> ActionResult:
        if self.db.get_world(guild_id) is None:
            return ActionResult(False, "A world must be created in this server before dumping items!")

        _, err = self._check_character_in_guild(guild_id, user_id)
        if err:
            return ActionResult(False, err)

        village = self.db.get_player_village(guild_id, user_id)
        if village is None:
            return ActionResult(False, "You must join a village before dumping items!")

        transferred = self.db.apply_dump(user_id, village["id"])
        if not transferred:
            return ActionResult(False, "Your inventory is empty.")

        summary = ", ".join(f"{qty} {item}" for item, qty in sorted(transferred.items()))
        return ActionResult(
            True,
            f"Dumped **{summary}** into village '{village['name']}'!",
            data={"transferred": transferred, "village": village["name"]},
        )

    def craft(self, guild_id: int, user_id: int, recipe_id: str) -> ActionResult:
        recipe = RECIPES.get(recipe_id)
        if recipe is None:
            return ActionResult(False, f"Unknown recipe '{recipe_id}'.")

        if self.db.get_world(guild_id) is None:
            return ActionResult(False, "A world must be created in this server first!")

        ch, err = self._check_character_in_guild(guild_id, user_id)
        if err:
            return ActionResult(False, err)

        action_cost = int(recipe["action_cost"])
        if ch["actions"] < action_cost:
            return ActionResult(False, "You don't have enough actions!")

        village = self.db.get_player_village(guild_id, user_id)
        if village is None:
            return ActionResult(False, "You must join a village before crafting!")

        required_tech = recipe.get("required_tech")
        if required_tech:
            techs = self.db.get_village_technologies(village["id"])
            if str(required_tech) not in techs:
                return ActionResult(
                    False,
                    f"Your village hasn't discovered the '{required_tech}' technology yet!",
                )

        ingredients: Dict[str, int] = dict(recipe["ingredients"])
        v_inv = self.db.get_village_inventory(village["id"])
        for item, qty in ingredients.items():
            if v_inv.get(item, 0) < qty:
                return ActionResult(
                    False,
                    f"Your village doesn't have enough {item} (needs {qty}, has {v_inv.get(item, 0)})!",
                )

        output_item = str(recipe["output"])
        output_qty = int(recipe["output_qty"])
        self.db.apply_craft(
            user_id=user_id,
            village_id=village["id"],
            ingredients=ingredients,
            output_item=output_item,
            output_qty=output_qty,
            action_cost=action_cost,
        )
        cost_str = ", ".join(f"{qty} {item}" for item, qty in ingredients.items())
        return ActionResult(
            True,
            f"{recipe['emoji']} You used **{cost_str}** to craft **{output_qty}x {output_item}** "
            f"for '{village['name']}'! (Actions left: {ch['actions'] - action_cost})",
            data={"output": output_item, "qty": output_qty},
        )

    def reflect(self, guild_id: int, user_id: int, tech_id: Optional[str] = None) -> ActionResult:
        if self.db.get_world(guild_id) is None:
            return ActionResult(False, "A world must be created in this server first!")

        ch, err = self._check_character_in_guild(guild_id, user_id)
        if err:
            return ActionResult(False, err)

        if ch["actions"] < 1:
            return ActionResult(False, "You don't have enough actions!")

        village = self.db.get_player_village(guild_id, user_id)
        if village is None:
            return ActionResult(False, "You must join a village before reflecting!")

        discovered_techs = set(self.db.get_village_technologies(village["id"]))
        v_inv = self.db.get_village_inventory(village["id"])

        target_id = tech_id
        if target_id is None:
            for tid, tdata in TECHS.items():
                if tid in discovered_techs:
                    continue
                prereqs = set(tdata.get("prerequisites", []))
                if prereqs.issubset(discovered_techs):
                    target_id = tid
                    break

        if target_id is None or target_id not in TECHS:
            return ActionResult(
                False,
                f"Village '{village['name']}' has already discovered all available technologies!",
            )

        if target_id in discovered_techs:
            return ActionResult(
                False,
                f"Village '{village['name']}' has already discovered '{target_id}'!",
            )

        tech = TECHS[target_id]
        prereqs = set(tech.get("prerequisites", []))
        missing_prereqs = prereqs - discovered_techs
        if missing_prereqs:
            return ActionResult(
                False,
                f"Missing prerequisite technologies: {', '.join(sorted(missing_prereqs))}.",
            )

        # Verify integer skill proficiency and village item requirements before spending an action.
        missing: List[str] = []
        for skill_id, req_prof in dict(tech.get("required_skill_proficiency", {})).items():
            cur_prof = self.db.get_skill(user_id, skill_id)["proficiency"]
            if cur_prof < int(req_prof):
                skill_name = SKILLS[skill_id]["name"]
                missing.append(f"{skill_name} proficiency ({cur_prof}/{req_prof})")
        for item, req_qty in dict(tech.get("required_village_items", {})).items():
            cur_qty = v_inv.get(item, 0)
            if cur_qty < int(req_qty):
                missing.append(f"village {item} ({cur_qty}/{req_qty})")

        if missing:
            return ActionResult(
                False,
                f"To reflect on **{tech['name']}**, you still need: {', '.join(missing)}.",
            )

        new_attempts = int(village["reflect_attempts"]) + 1
        chance = min(1.0, float(tech["chance_per_attempt"]) * new_attempts)
        if self.rng.random() < chance:
            self.db.apply_reflect_result(
                user_id=user_id,
                village_id=village["id"],
                tech_id=target_id,
                discovered=True,
                new_attempts=0,
                action_cost=1,
            )
            return ActionResult(
                True,
                f"\U0001f4a1 You discovered the **'{tech['name']}'** technology for '{village['name']}'! "
                f"(Actions left: {ch['actions'] - 1})",
                discovered=target_id,
            )

        self.db.apply_reflect_result(
            user_id=user_id,
            village_id=village["id"],
            tech_id=target_id,
            discovered=False,
            new_attempts=new_attempts,
            action_cost=1,
        )
        return ActionResult(
            True,
            f"You spent some time reflecting on **{tech['name']}**, but didn't discover it yet. "
            f"(Attempt #{new_attempts}, chance was {chance * 100:.0f}%, actions left: {ch['actions'] - 1})",
        )

    # ---- Scheduled lifecycle tasks ----

    def run_age_increment(self) -> int:
        return self.db.increment_all_ages()

    def run_actions_reset(self) -> int:
        return self.db.reset_all_actions(GAME_CONFIG["MAX_ACTIONS"])

    def run_death_checks(self) -> List[Tuple[int, str, int]]:
        """Evaluate daily mortality for all characters and cascade-remove the dead."""
        deaths: List[Tuple[int, str, int]] = []
        for ch in self.db.get_all_characters():
            death_chance = calculate_death_chance(ch["age"], ch["health"])
            if self.rng.random() * 100.0 < death_chance:
                deaths.append((ch["user_id"], ch["name"], ch["age"]))

        if deaths:
            self.db.delete_characters_batch([uid for uid, _, _ in deaths])
        return deaths

    # ---- Read helpers / summaries ----

    def format_character_summary(self, guild_id: int, user_id: int) -> str:
        ch, err = self._check_character_in_guild(guild_id, user_id)
        if err:
            return err

        inv = self.db.get_character_inventory(user_id)
        skills = self.db.get_all_skills(user_id)
        village = self.db.get_player_village(guild_id, user_id)
        village_str = village["name"] if village else "None"

        lines = [
            f"**{ch['name']}** — Age {ch['age']} | HP {ch['health']} | "
            f"Actions {ch['actions']}/{GAME_CONFIG['MAX_ACTIONS']}",
            f"Village: **{village_str}** | Daily mortality: {calculate_death_chance(ch['age'], ch['health']):.2f}%",
        ]
        if skills:
            skill_parts = []
            for sid, sdata in sorted(skills.items()):
                sname = SKILLS.get(sid, {}).get("name", sid)
                needed = xp_for_next_level(sdata["level"])
                skill_parts.append(
                    f"{sname} Lv.{sdata['level']} (XP {sdata['xp']}/{needed}, Prof {sdata['proficiency']}/{GAME_CONFIG['PROFICIENCY_CAP']})"
                )
            lines.append("Skills: " + " • ".join(skill_parts))

        if inv:
            inv_str = ", ".join(f"{k}: {v}" for k, v in sorted(inv.items()))
            lines.append(f"Inventory ({sum(inv.values())}/{GAME_CONFIG['INVENTORY_CAP']}): {inv_str}")
        else:
            lines.append(f"Inventory (0/{GAME_CONFIG['INVENTORY_CAP']}): empty")
        return "\n".join(lines)

    def format_inventory(self, guild_id: int, user_id: int) -> str:
        _, err = self._check_character_in_guild(guild_id, user_id)
        if err:
            return err
        inv = self.db.get_character_inventory(user_id)
        if not inv:
            return f"Your inventory is empty (0/{GAME_CONFIG['INVENTORY_CAP']})."
        lines = "\n".join(f"{k}: {v}" for k, v in sorted(inv.items()))
        return f"Your inventory ({sum(inv.values())}/{GAME_CONFIG['INVENTORY_CAP']}):\n```\n{lines}\n```"

    def format_village_inventory(self, guild_id: int, user_id: int) -> str:
        if self.db.get_world(guild_id) is None:
            return "A world must be created in this server first!"
        _, err = self._check_character_in_guild(guild_id, user_id)
        if err:
            return err
        village = self.db.get_player_village(guild_id, user_id)
        if village is None:
            return "You must join a village first!"
        inv = self.db.get_village_inventory(village["id"])
        techs = self.db.get_village_technologies(village["id"])
        tech_line = f"Techs: {', '.join(techs)}" if techs else "Techs: none"
        if not inv:
            return f"Village **{village['name']}** ({tech_line})\nInventory is empty."
        lines = "\n".join(f"{k}: {v}" for k, v in sorted(inv.items()))
        return f"Village **{village['name']}** ({tech_line})\n```\n{lines}\n```"

    def get_dashboard_markdown(self, guild_id: Optional[int]) -> str:
        if guild_id is None:
            return (
                "# Village Dashboard\n"
                "Click an action below to play without spamming commands.\n"
                "Use `/world_create`, `/char_create`, `/village_create`, or `/village_join` to get started."
            )

        world = self.db.get_world(guild_id)
        if world is None:
            return (
                "# Village Dashboard\n"
                "No world exists in this server yet.\n"
                "Run `/world_create` to generate a world, then `/char_create` and `/village_create`!"
            )

        villages = self.db.get_guild_villages(guild_id)
        lines = [
            f"# {world['name']} — Village Dashboard",
            f"Hectares: **{world['hectares']}** • Trees remaining: **{world['total_trees']:,}** • Villages: **{len(villages)}**",
        ]
        if villages:
            lines.append("")
            for v in villages[:8]:
                inv_summary = (
                    ", ".join(f"{k}: {qty}" for k, qty in sorted(v["inventory"].items()))
                    if v["inventory"]
                    else "empty"
                )
                tech_summary = ", ".join(v["technologies"]) if v["technologies"] else "none"
                lines.append(
                    f"**{v['name']}** ({v['member_count']} member{'s' if v['member_count'] != 1 else ''}) — "
                    f"Tech: {tech_summary} | Stock: {inv_summary}"
                )
            if len(villages) > 8:
                lines.append(f"*…and {len(villages) - 8} more village(s).*")
        else:
            lines.append("\nNo villages yet — use `/village_create` to found the first one!")

        lines.append("\n*Click a button below to act — results reply privately to avoid channel spam.*")
        return "\n".join(lines)
