"""Unit tests verifying bug fixes, SQLite persistence, migration, and UI view."""

import ast
import json
import os
import random
import sqlite3
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from db import GameDB
from game import GameEngine, calculate_death_chance
from game_data import GAME_CONFIG
from ui_views import DashboardView


class TestGameFixes(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test.db")
        self.db = GameDB(self.db_path)
        self.rng = random.Random(42)
        self.engine = GameEngine(self.db, rng=self.rng)
        self.guild_id = 1111
        self.user_id = 2222

    def tearDown(self) -> None:
        self.db.close()
        self.tmpdir.cleanup()

    def _setup_world_and_char(self) -> None:
        self.assertTrue(self.engine.create_world(self.guild_id, "TestWorld").ok)
        self.assertTrue(self.engine.create_character(self.guild_id, self.user_id, "Hero").ok)

    def test_mortality_curve_survivable_and_no_overlap(self) -> None:
        self.assertAlmostEqual(calculate_death_chance(18, 100), 0.01)
        self.assertAlmostEqual(calculate_death_chance(25, 100), 0.15)
        self.assertAlmostEqual(calculate_death_chance(65, 100), 4.0)
        self.assertAlmostEqual(calculate_death_chance(70, 100), 14.0)
        self.assertAlmostEqual(calculate_death_chance(89, 100), 35.0)
        self.assertAlmostEqual(calculate_death_chance(90, 100), 70.0)
        self.assertAlmostEqual(calculate_death_chance(105, 100), 90.0)
        self.assertEqual(calculate_death_chance(20, 0), 100.0)
        self.assertEqual(calculate_death_chance(20, -5), 100.0)
        self.assertLessEqual(calculate_death_chance(120, 1), 100.0)

    def test_no_keyerror_without_village(self) -> None:
        self._setup_world_and_char()
        self.assertFalse(self.engine.dump(self.guild_id, self.user_id).ok)
        self.assertIn("village", self.engine.format_village_inventory(self.guild_id, self.user_id).lower())
        self.assertFalse(self.engine.reflect(self.guild_id, self.user_id).ok)
        self.assertFalse(self.engine.gather(self.guild_id, self.user_id, "wood").ok)
        self.assertFalse(self.engine.craft(self.guild_id, self.user_id, "Stone Axe").ok)

    def test_create_village_initializes_inventory_safely(self) -> None:
        self._setup_world_and_char()
        self.assertTrue(self.engine.create_village(self.guild_id, self.user_id, "Oak").ok)
        village = self.db.get_player_village(self.guild_id, self.user_id)
        self.assertIsNotNone(village)
        self.assertEqual(self.db.get_village_inventory(village["id"]), {})
        self.assertFalse(self.engine.reflect(self.guild_id, self.user_id).ok)
        self.assertFalse(self.engine.gather(self.guild_id, self.user_id, "wood").ok)
        self.assertFalse(self.engine.craft(self.guild_id, self.user_id, "Stone Axe").ok)

    def test_integer_proficiency_no_float_drift_and_accurate_message(self) -> None:
        self._setup_world_and_char()
        self.assertTrue(self.engine.create_village(self.guild_id, self.user_id, "Oak").ok)
        for _ in range(100):
            self.db.reset_all_actions(GAME_CONFIG["MAX_ACTIONS"])
            res = self.engine.gather(self.guild_id, self.user_id, "stones")
            self.assertTrue(res.ok)
            self.assertIn("+1 Stoning proficiency", res.message)
            self.engine.dump(self.guild_id, self.user_id)

        skill = self.db.get_skill(self.user_id, "stoning")
        self.assertIsInstance(skill["proficiency"], int)
        self.assertEqual(skill["proficiency"], 100)
        self.assertEqual(skill["level"], 2)  # Level 1 -> 2 at 100 XP

    def test_reflect_success_returns_discovery_and_deducts_action(self) -> None:
        self._setup_world_and_char()
        self.assertTrue(self.engine.create_village(self.guild_id, self.user_id, "Oak").ok)
        village = self.db.get_player_village(self.guild_id, self.user_id)

        self.db.set_skill(self.user_id, "stoning", level=1, xp=0, proficiency=100)
        with self.db.conn:
            self.db.conn.execute(
                "INSERT INTO village_inventory (village_id, item, quantity) VALUES (?, 'stones', 300)",
                (village["id"],),
            )
            # Set reflect_attempts so next attempt is guaranteed 100% chance.
            self.db.conn.execute(
                "UPDATE villages SET reflect_attempts = 99 WHERE id = ?",
                (village["id"],),
            )

        actions_before = self.db.get_character(self.user_id)["actions"]
        res = self.engine.reflect(self.guild_id, self.user_id)
        self.assertTrue(res.ok)
        self.assertEqual(res.discovered, "SHAPING")
        self.assertIn("discovered", res.message.lower())
        self.assertNotIn("didn't discover", res.message.lower())
        self.assertEqual(self.db.get_character(self.user_id)["actions"], actions_before - 1)
        self.assertIn("SHAPING", self.db.get_village_technologies(village["id"]))

        # Village should reject reflecting again on an already-known tech without wasting actions.
        res2 = self.engine.reflect(self.guild_id, self.user_id)
        self.assertFalse(res2.ok)
        self.assertEqual(self.db.get_character(self.user_id)["actions"], actions_before - 1)

    def test_craft_costs_action_and_wood_enforces_inventory_cap(self) -> None:
        self._setup_world_and_char()
        self.assertTrue(self.engine.create_village(self.guild_id, self.user_id, "Oak").ok)
        village = self.db.get_player_village(self.guild_id, self.user_id)
        with self.db.conn:
            self.db.conn.execute(
                "INSERT INTO village_technologies (village_id, tech_id) VALUES (?, 'SHAPING')",
                (village["id"],),
            )
            self.db.conn.execute(
                "INSERT INTO village_inventory (village_id, item, quantity) VALUES (?, 'stones', 4)",
                (village["id"],),
            )

        actions_before = self.db.get_character(self.user_id)["actions"]
        craft_res = self.engine.craft(self.guild_id, self.user_id, "Stone Axe")
        self.assertTrue(craft_res.ok)
        self.assertEqual(self.db.get_character(self.user_id)["actions"], actions_before - 1)
        v_inv = self.db.get_village_inventory(village["id"])
        self.assertEqual(v_inv["stones"], 2)
        self.assertEqual(v_inv["Stone Axe"], 1)

        # Fill personal inventory to cap (5) with wood and verify the 6th cut is blocked.
        for _ in range(5):
            r = self.engine.gather(self.guild_id, self.user_id, "wood")
            self.assertTrue(r.ok)
        blocked = self.engine.gather(self.guild_id, self.user_id, "wood")
        self.assertFalse(blocked.ok)
        self.assertIn("full", blocked.message.lower())
        self.assertEqual(sum(self.db.get_character_inventory(self.user_id).values()), 5)

    def test_persistence_across_restart_without_manual_save(self) -> None:
        self._setup_world_and_char()
        self.assertTrue(self.engine.create_village(self.guild_id, self.user_id, "Oak").ok)
        self.assertTrue(self.engine.gather(self.guild_id, self.user_id, "stones").ok)
        self.db.close()

        reopened = GameDB(self.db_path)
        try:
            self.assertIsNotNone(reopened.get_world(self.guild_id))
            self.assertEqual(reopened.get_character_inventory(self.user_id), {"stones": 1})
            self.assertEqual(reopened.get_skill(self.user_id, "stoning")["proficiency"], 1)
            self.assertEqual(reopened.get_player_village(self.guild_id, self.user_id)["name"], "Oak")
        finally:
            reopened.close()
        self.db = GameDB(self.db_path)

    def test_death_removes_character_and_village_membership(self) -> None:
        self._setup_world_and_char()
        self.assertTrue(self.engine.create_village(self.guild_id, self.user_id, "Oak").ok)
        village = self.db.get_player_village(self.guild_id, self.user_id)
        # Force deterministic death (health=0 -> 100%).
        with self.db.conn:
            self.db.conn.execute("UPDATE characters SET health = 0 WHERE user_id = ?", (self.user_id,))
        deaths = self.engine.run_death_checks()
        self.assertEqual(len(deaths), 1)
        self.assertEqual(deaths[0][0], self.user_id)
        self.assertIsNone(self.db.get_character(self.user_id))
        self.assertEqual(self.db.get_village_members(village["id"]), [])
        self.assertIsNone(self.db.get_player_village(self.guild_id, self.user_id))

    def test_legacy_json_migration(self) -> None:
        legacy_path = os.path.join(self.tmpdir.name, "legacy.db")
        conn = sqlite3.connect(legacy_path)
        conn.execute("CREATE TABLE data (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        worlds = {"99": {"name": "OldWorld", "hectares": 3, "trees": [10, 20, 30]}}
        chars = {
            "42": {
                "name": "Elder",
                "health": 80,
                "age": 60,
                "inventory": {"stones": 3},
                "actions": 10,
                "stonelevel": 2,
                "PStoning": 0.9999999999999999,
                "StoningXP": 12,
            }
        }
        villages = {
            "99": {
                "OldTown": {
                    "name": "OldTown",
                    "members": [42, 999999],  # 999999 is dead/dangling
                    "technologies": ["SHAPING"],
                    "reflect_attempts": 5,
                    # Intentionally missing "inventory" key
                }
            }
        }
        conn.executemany(
            "INSERT INTO data (key, value) VALUES (?, ?)",
            [
                ("worlds", json.dumps(worlds)),
                ("characters", json.dumps(chars)),
                ("villages", json.dumps(villages)),
            ],
        )
        conn.commit()
        conn.close()

        migrated = GameDB(legacy_path)
        try:
            self.assertEqual(migrated.get_world(99)["total_trees"], 60)
            self.assertEqual(migrated.get_skill(42, "stoning")["proficiency"], 100)
            village = migrated.get_player_village(99, 42)
            self.assertEqual(village["name"], "OldTown")
            self.assertEqual(migrated.get_village_members(village["id"]), [42])
            self.assertEqual(migrated.get_village_inventory(village["id"]), {})
            self.assertEqual(migrated.get_village_technologies(village["id"]), ["SHAPING"])
        finally:
            migrated.close()

    def test_components_v2_dashboard_view_persistent_and_consistent(self) -> None:
        self._setup_world_and_char()
        template_view = DashboardView(self.engine)
        guild_view = DashboardView(self.engine, self.guild_id)

        self.assertTrue(template_view.is_persistent())
        self.assertTrue(guild_view.is_persistent())

        def collect_custom_ids(view: DashboardView):
            ids = []
            for item in view.walk_children():
                cid = getattr(item, "custom_id", None)
                if cid is not None:
                    ids.append(cid)
            return ids

        t_ids = collect_custom_ids(template_view)
        g_ids = collect_custom_ids(guild_view)
        self.assertGreater(len(t_ids), 0)
        self.assertEqual(len(t_ids), len(set(t_ids)))  # all unique
        self.assertEqual(t_ids, g_ids)  # guild-rendered matches registered template
        self.assertIsInstance(guild_view.to_components(), list)

    def test_worker_decorators_and_guards(self) -> None:
        worker_path = os.path.join(ROOT, "worker.py")
        with open(worker_path, "r", encoding="utf-8") as fh:
            source = fh.read()
        tree = ast.parse(source, filename=worker_path)

        before_loop_funcs = []
        for node in ast.walk(tree):
            if isinstance(node, ast.AsyncFunctionDef):
                for dec in node.decorator_list:
                    if isinstance(dec, ast.Attribute) and dec.attr == "before_loop":
                        before_loop_funcs.append(node.name)

        self.assertEqual(
            set(before_loop_funcs),
            {
                "before_age_increment_task",
                "before_actions_reset_task",
                "before_death_check_task",
            },
        )
        self.assertEqual(source.count(".is_running()"), 3)
        self.assertIn("self.add_view(DashboardView(self.engine))", source)


if __name__ == "__main__":
    unittest.main()
