"""Data-driven configuration for skills, resources, technologies, and recipes.

Add new skills, resources, tools, or technologies here instead of duplicating
command handlers.
"""

from typing import Dict, List, Tuple

GAME_CONFIG = {
    "MAX_ACTIONS": 16,
    "INVENTORY_CAP": 5,
    "WORLD_HECTARES": 50,
    "TREES_MIN": 1000,
    "TREES_MAX": 2500,
    "XP_BASE": 100,
    "XP_SCALE": 1.5,
    "PROFICIENCY_CAP": 100,
    "STARTING_AGE": 18,
    "STARTING_HEALTH": 100,
    "OWNER_ID": 362331212192153610,
}

# (max_age_inclusive, base_rate) where daily death chance (%) = base_rate / (health * 10).
# At 100 health this scales smoothly from 0.01%/day (teens) to 4.0%/day (60s),
# 14.0%/day (70s), 35.0%/day (80s), 70.0%/day (90s), and 90.0%/day (100+).
MORTALITY_RATES: List[Tuple[int, float]] = [
    (9, 50.0),
    (19, 10.0),
    (29, 150.0),
    (39, 200.0),
    (49, 510.0),
    (59, 1000.0),
    (69, 4000.0),
    (79, 14000.0),
    (89, 35000.0),
    (99, 70000.0),
]
MORTALITY_RATE_100_PLUS: float = 90000.0

SKILLS: Dict[str, Dict[str, str]] = {
    "stoning": {
        "name": "Stoning",
        "description": "Gathering and working raw stone.",
    },
    "wooding": {
        "name": "Wooding",
        "description": "Felling trees and gathering timber.",
    },
}

RESOURCES: Dict[str, Dict[str, object]] = {
    "stones": {
        "name": "Stones",
        "verb": "collected",
        "skill": "stoning",
        "action_cost": 1,
        "base_yield": 1,
        "world_pool": None,
        "required_tool": None,
        "emoji": "\U0001faa8",
    },
    "wood": {
        "name": "Wood",
        "verb": "cut",
        "skill": "wooding",
        "action_cost": 1,
        "base_yield": 1,
        "world_pool": "trees",
        "required_tool": "Stone Axe",
        "emoji": "\U0001fab5",
    },
}

TECHS: Dict[str, Dict[str, object]] = {
    "SHAPING": {
        "name": "SHAPING",
        "description": "Learn to shape stones into basic tools.",
        "prerequisites": [],
        "required_skill_proficiency": {"stoning": 100},
        "required_village_items": {"stones": 300},
        "chance_per_attempt": 0.01,
    },
}

RECIPES: Dict[str, Dict[str, object]] = {
    "Stone Axe": {
        "name": "Stone Axe",
        "description": "Required in the village inventory to cut wood.",
        "output": "Stone Axe",
        "output_qty": 1,
        "action_cost": 1,
        "required_tech": "SHAPING",
        "ingredients": {"stones": 2},
        "emoji": "\U0001fa93",
    },
}


def xp_for_next_level(level: int) -> int:
    """XP required to advance from `level` to `level + 1`."""
    return int(round(GAME_CONFIG["XP_BASE"] * (GAME_CONFIG["XP_SCALE"] ** (level - 1))))
