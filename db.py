"""Normalized SQLite persistence layer with automatic commit-on-write.

Automatically migrates any legacy key/value JSON `data` table into normalized
relational tables on startup so existing saves are preserved safely.
"""

import json
import sqlite3
from typing import Any, Dict, List, Optional, Tuple


class GameDB:
    def __init__(self, db_path: str = "discord_bot.db") -> None:
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        if db_path != ":memory:":
            self.conn.execute("PRAGMA journal_mode = WAL")
        self._init_schema()
        self._migrate_legacy_data()

    def close(self) -> None:
        if self.conn:
            self.conn.close()

    def checkpoint(self) -> None:
        self.conn.commit()
        if self.db_path != ":memory:":
            self.conn.execute("PRAGMA wal_checkpoint(PASSIVE)")

    def _init_schema(self) -> None:
        with self.conn:
            self.conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS worlds (
                    guild_id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    hectares INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS tiles (
                    guild_id INTEGER NOT NULL,
                    tile_index INTEGER NOT NULL,
                    trees INTEGER NOT NULL,
                    PRIMARY KEY (guild_id, tile_index),
                    FOREIGN KEY (guild_id) REFERENCES worlds(guild_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS characters (
                    user_id INTEGER PRIMARY KEY,
                    guild_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    health INTEGER NOT NULL,
                    age INTEGER NOT NULL,
                    actions INTEGER NOT NULL,
                    FOREIGN KEY (guild_id) REFERENCES worlds(guild_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS character_inventory (
                    user_id INTEGER NOT NULL,
                    item TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    PRIMARY KEY (user_id, item),
                    FOREIGN KEY (user_id) REFERENCES characters(user_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS character_skills (
                    user_id INTEGER NOT NULL,
                    skill_id TEXT NOT NULL,
                    level INTEGER NOT NULL,
                    xp INTEGER NOT NULL,
                    proficiency INTEGER NOT NULL,
                    PRIMARY KEY (user_id, skill_id),
                    FOREIGN KEY (user_id) REFERENCES characters(user_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS villages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    reflect_attempts INTEGER NOT NULL DEFAULT 0,
                    UNIQUE (guild_id, name),
                    FOREIGN KEY (guild_id) REFERENCES worlds(guild_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS village_members (
                    village_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    PRIMARY KEY (village_id, user_id),
                    UNIQUE (user_id),
                    FOREIGN KEY (village_id) REFERENCES villages(id) ON DELETE CASCADE,
                    FOREIGN KEY (user_id) REFERENCES characters(user_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS village_inventory (
                    village_id INTEGER NOT NULL,
                    item TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    PRIMARY KEY (village_id, item),
                    FOREIGN KEY (village_id) REFERENCES villages(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS village_technologies (
                    village_id INTEGER NOT NULL,
                    tech_id TEXT NOT NULL,
                    PRIMARY KEY (village_id, tech_id),
                    FOREIGN KEY (village_id) REFERENCES villages(id) ON DELETE CASCADE
                );
                """
            )

    def _migrate_legacy_data(self) -> None:
        """One-time migration from the old `data(key, value)` JSON blob table."""
        cur = self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='data'"
        )
        if cur.fetchone() is None:
            return

        # Only migrate if normalized tables are empty.
        has_worlds = self.conn.execute("SELECT 1 FROM worlds LIMIT 1").fetchone()
        if has_worlds is not None:
            return

        rows = dict(self.conn.execute("SELECT key, value FROM data").fetchall())
        if not rows:
            return

        legacy_worlds = {int(k): v for k, v in json.loads(rows.get("worlds", "{}")).items()}
        legacy_chars = {int(k): v for k, v in json.loads(rows.get("characters", "{}")).items()}
        legacy_villages = {int(k): v for k, v in json.loads(rows.get("villages", "{}")).items()}

        # Build a best-effort user -> guild lookup from village memberships.
        user_guild: Dict[int, int] = {}
        for guild_id, guild_villages in legacy_villages.items():
            for village in guild_villages.values():
                for member_id in village.get("members", []):
                    user_guild[int(member_id)] = guild_id
        default_guild = next(iter(legacy_worlds.keys()), None)

        with self.conn:
            for guild_id, w in legacy_worlds.items():
                trees = list(w.get("trees", []))
                hectares = int(w.get("hectares", len(trees)))
                self.conn.execute(
                    "INSERT OR IGNORE INTO worlds (guild_id, name, hectares) VALUES (?, ?, ?)",
                    (guild_id, w.get("name", "World"), hectares),
                )
                for idx, count in enumerate(trees):
                    self.conn.execute(
                        "INSERT OR IGNORE INTO tiles (guild_id, tile_index, trees) VALUES (?, ?, ?)",
                        (guild_id, idx, max(0, int(count))),
                    )

            for user_id, ch in legacy_chars.items():
                guild_id = user_guild.get(user_id, default_guild)
                if guild_id is None or guild_id not in legacy_worlds:
                    continue
                self.conn.execute(
                    """
                    INSERT OR IGNORE INTO characters (user_id, guild_id, name, health, age, actions)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        user_id,
                        guild_id,
                        ch.get("name", "Unnamed"),
                        int(ch.get("health", 100)),
                        int(ch.get("age", 18)),
                        int(ch.get("actions", 16)),
                    ),
                )
                for item, qty in ch.get("inventory", {}).items():
                    if int(qty) > 0:
                        self.conn.execute(
                            """
                            INSERT OR REPLACE INTO character_inventory (user_id, item, quantity)
                            VALUES (?, ?, ?)
                            """,
                            (user_id, str(item), int(qty)),
                        )

                # Convert float PStoning/PWooding (0.01 per action) to integer proficiency (1 per action).
                p_stoning = ch.get("PStoning", 0)
                prof_stoning = int(round(p_stoning * 100)) if isinstance(p_stoning, float) else int(p_stoning)
                self.conn.execute(
                    """
                    INSERT OR REPLACE INTO character_skills (user_id, skill_id, level, xp, proficiency)
                    VALUES (?, 'stoning', ?, ?, ?)
                    """,
                    (
                        user_id,
                        int(ch.get("stonelevel", 1)),
                        int(ch.get("StoningXP", 0)),
                        max(0, prof_stoning),
                    ),
                )
                if any(k in ch for k in ("woodinglevel", "WoodingXP", "PWooding")):
                    p_wooding = ch.get("PWooding", 0)
                    prof_wooding = int(round(p_wooding * 100)) if isinstance(p_wooding, float) else int(p_wooding)
                    self.conn.execute(
                        """
                        INSERT OR REPLACE INTO character_skills (user_id, skill_id, level, xp, proficiency)
                        VALUES (?, 'wooding', ?, ?, ?)
                        """,
                        (
                            user_id,
                            int(ch.get("woodinglevel", 1)),
                            int(ch.get("WoodingXP", 0)),
                            max(0, prof_wooding),
                        ),
                    )

            for guild_id, guild_villages in legacy_villages.items():
                if guild_id not in legacy_worlds:
                    continue
                for v_name, v in guild_villages.items():
                    cur = self.conn.execute(
                        """
                        INSERT OR IGNORE INTO villages (guild_id, name, reflect_attempts)
                        VALUES (?, ?, ?)
                        """,
                        (guild_id, v.get("name", v_name), int(v.get("reflect_attempts", 0))),
                    )
                    village_id = cur.lastrowid
                    if not village_id:
                        row = self.conn.execute(
                            "SELECT id FROM villages WHERE guild_id = ? AND name = ?",
                            (guild_id, v.get("name", v_name)),
                        ).fetchone()
                        if row is None:
                            continue
                        village_id = row["id"]

                    for member_id in v.get("members", []):
                        mid = int(member_id)
                        # Drop dangling references to dead/missing characters.
                        if mid in legacy_chars:
                            self.conn.execute(
                                "INSERT OR IGNORE INTO village_members (village_id, user_id) VALUES (?, ?)",
                                (village_id, mid),
                            )
                    for item, qty in v.get("inventory", {}).items():
                        if int(qty) > 0:
                            self.conn.execute(
                                """
                                INSERT OR REPLACE INTO village_inventory (village_id, item, quantity)
                                VALUES (?, ?, ?)
                                """,
                                (village_id, str(item), int(qty)),
                            )
                    for tech in v.get("technologies", []):
                        self.conn.execute(
                            "INSERT OR IGNORE INTO village_technologies (village_id, tech_id) VALUES (?, ?)",
                            (village_id, str(tech)),
                        )

            self.conn.execute("ALTER TABLE data RENAME TO data_legacy_backup")

    # ---- Worlds & tiles ----

    def get_world(self, guild_id: int) -> Optional[Dict[str, Any]]:
        row = self.conn.execute(
            "SELECT guild_id, name, hectares FROM worlds WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        if row is None:
            return None
        tree_row = self.conn.execute(
            "SELECT COALESCE(SUM(trees), 0) AS total_trees FROM tiles WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        return {
            "guild_id": row["guild_id"],
            "name": row["name"],
            "hectares": row["hectares"],
            "total_trees": int(tree_row["total_trees"]),
        }

    def create_world(self, guild_id: int, name: str, tile_trees: List[int]) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO worlds (guild_id, name, hectares) VALUES (?, ?, ?)",
                (guild_id, name, len(tile_trees)),
            )
            self.conn.executemany(
                "INSERT INTO tiles (guild_id, tile_index, trees) VALUES (?, ?, ?)",
                [(guild_id, idx, trees) for idx, trees in enumerate(tile_trees)],
            )

    def get_nonempty_tree_tiles(self, guild_id: int) -> List[int]:
        rows = self.conn.execute(
            "SELECT tile_index FROM tiles WHERE guild_id = ? AND trees > 0",
            (guild_id,),
        ).fetchall()
        return [int(r["tile_index"]) for r in rows]

    def decrement_tile_trees(self, guild_id: int, tile_index: int, amount: int = 1) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE tiles SET trees = MAX(0, trees - ?) WHERE guild_id = ? AND tile_index = ?",
                (amount, guild_id, tile_index),
            )

    # ---- Characters ----

    def get_character(self, user_id: int) -> Optional[Dict[str, Any]]:
        row = self.conn.execute(
            "SELECT user_id, guild_id, name, health, age, actions FROM characters WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        return dict(row) if row is not None else None

    def get_all_characters(self) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT user_id, guild_id, name, health, age, actions FROM characters"
        ).fetchall()
        return [dict(r) for r in rows]

    def create_character(
        self,
        user_id: int,
        guild_id: int,
        name: str,
        health: int,
        age: int,
        actions: int,
    ) -> None:
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO characters (user_id, guild_id, name, health, age, actions)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (user_id, guild_id, name, health, age, actions),
            )

    def delete_character(self, user_id: int) -> None:
        # ON DELETE CASCADE removes inventory, skills, and village_members rows atomically.
        with self.conn:
            self.conn.execute("DELETE FROM characters WHERE user_id = ?", (user_id,))

    def decrement_character_actions(self, user_id: int, amount: int) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE characters SET actions = actions - ? WHERE user_id = ?",
                (amount, user_id),
            )

    def increment_all_ages(self) -> int:
        with self.conn:
            cur = self.conn.execute("UPDATE characters SET age = age + 1")
            return cur.rowcount

    def reset_all_actions(self, max_actions: int) -> int:
        with self.conn:
            cur = self.conn.execute("UPDATE characters SET actions = ?", (max_actions,))
            return cur.rowcount

    def get_character_inventory(self, user_id: int) -> Dict[str, int]:
        rows = self.conn.execute(
            "SELECT item, quantity FROM character_inventory WHERE user_id = ? AND quantity > 0",
            (user_id,),
        ).fetchall()
        return {str(r["item"]): int(r["quantity"]) for r in rows}

    def add_character_item(self, user_id: int, item: str, quantity: int) -> None:
        if quantity <= 0:
            return
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO character_inventory (user_id, item, quantity)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id, item) DO UPDATE SET quantity = quantity + excluded.quantity
                """,
                (user_id, item, quantity),
            )

    def get_skill(self, user_id: int, skill_id: str) -> Dict[str, int]:
        row = self.conn.execute(
            """
            SELECT level, xp, proficiency FROM character_skills
            WHERE user_id = ? AND skill_id = ?
            """,
            (user_id, skill_id),
        ).fetchone()
        if row is None:
            return {"level": 1, "xp": 0, "proficiency": 0}
        return {
            "level": int(row["level"]),
            "xp": int(row["xp"]),
            "proficiency": int(row["proficiency"]),
        }

    def get_all_skills(self, user_id: int) -> Dict[str, Dict[str, int]]:
        rows = self.conn.execute(
            "SELECT skill_id, level, xp, proficiency FROM character_skills WHERE user_id = ?",
            (user_id,),
        ).fetchall()
        return {
            str(r["skill_id"]): {
                "level": int(r["level"]),
                "xp": int(r["xp"]),
                "proficiency": int(r["proficiency"]),
            }
            for r in rows
        }

    def set_skill(self, user_id: int, skill_id: str, level: int, xp: int, proficiency: int) -> None:
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO character_skills (user_id, skill_id, level, xp, proficiency)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id, skill_id) DO UPDATE SET
                    level = excluded.level,
                    xp = excluded.xp,
                    proficiency = excluded.proficiency
                """,
                (user_id, skill_id, level, xp, proficiency),
            )

    # ---- Villages ----

    def create_village(self, guild_id: int, name: str, founder_user_id: int) -> int:
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO villages (guild_id, name, reflect_attempts) VALUES (?, ?, 0)",
                (guild_id, name),
            )
            village_id = int(cur.lastrowid)
            self.conn.execute(
                "INSERT INTO village_members (village_id, user_id) VALUES (?, ?)",
                (village_id, founder_user_id),
            )
            return village_id

    def get_village_by_name(self, guild_id: int, name: str) -> Optional[Dict[str, Any]]:
        row = self.conn.execute(
            "SELECT id, guild_id, name, reflect_attempts FROM villages WHERE guild_id = ? AND name = ?",
            (guild_id, name),
        ).fetchone()
        return dict(row) if row is not None else None

    def get_player_village(self, guild_id: int, user_id: int) -> Optional[Dict[str, Any]]:
        row = self.conn.execute(
            """
            SELECT v.id, v.guild_id, v.name, v.reflect_attempts
            FROM villages v
            JOIN village_members vm ON vm.village_id = v.id
            WHERE v.guild_id = ? AND vm.user_id = ?
            """,
            (guild_id, user_id),
        ).fetchone()
        return dict(row) if row is not None else None

    def join_village(self, village_id: int, user_id: int) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO village_members (village_id, user_id) VALUES (?, ?)",
                (village_id, user_id),
            )

    def get_village_members(self, village_id: int) -> List[int]:
        rows = self.conn.execute(
            "SELECT user_id FROM village_members WHERE village_id = ?",
            (village_id,),
        ).fetchall()
        return [int(r["user_id"]) for r in rows]

    def get_guild_villages(self, guild_id: int) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT v.id, v.name, v.reflect_attempts,
                   COUNT(DISTINCT vm.user_id) AS member_count
            FROM villages v
            LEFT JOIN village_members vm ON vm.village_id = v.id
            WHERE v.guild_id = ?
            GROUP BY v.id
            ORDER BY v.name
            """,
            (guild_id,),
        ).fetchall()
        result: List[Dict[str, Any]] = []
        for r in rows:
            vid = int(r["id"])
            result.append(
                {
                    "id": vid,
                    "name": r["name"],
                    "reflect_attempts": int(r["reflect_attempts"]),
                    "member_count": int(r["member_count"]),
                    "inventory": self.get_village_inventory(vid),
                    "technologies": self.get_village_technologies(vid),
                }
            )
        return result

    def get_village_inventory(self, village_id: int) -> Dict[str, int]:
        rows = self.conn.execute(
            "SELECT item, quantity FROM village_inventory WHERE village_id = ? AND quantity > 0",
            (village_id,),
        ).fetchall()
        return {str(r["item"]): int(r["quantity"]) for r in rows}

    def get_village_technologies(self, village_id: int) -> List[str]:
        rows = self.conn.execute(
            "SELECT tech_id FROM village_technologies WHERE village_id = ? ORDER BY tech_id",
            (village_id,),
        ).fetchall()
        return [str(r["tech_id"]) for r in rows]

    # ---- Atomic multi-step mutations ----

    def apply_gather(
        self,
        user_id: int,
        guild_id: int,
        resource_item: str,
        amount: int,
        skill_id: str,
        new_level: int,
        new_xp: int,
        new_proficiency: int,
        action_cost: int,
        tree_tile_index: Optional[int] = None,
    ) -> None:
        with self.conn:
            if tree_tile_index is not None:
                self.conn.execute(
                    "UPDATE tiles SET trees = MAX(0, trees - 1) WHERE guild_id = ? AND tile_index = ?",
                    (guild_id, tree_tile_index),
                )
            self.conn.execute(
                """
                INSERT INTO character_inventory (user_id, item, quantity)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id, item) DO UPDATE SET quantity = quantity + excluded.quantity
                """,
                (user_id, resource_item, amount),
            )
            self.conn.execute(
                """
                INSERT INTO character_skills (user_id, skill_id, level, xp, proficiency)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id, skill_id) DO UPDATE SET
                    level = excluded.level,
                    xp = excluded.xp,
                    proficiency = excluded.proficiency
                """,
                (user_id, skill_id, new_level, new_xp, new_proficiency),
            )
            self.conn.execute(
                "UPDATE characters SET actions = actions - ? WHERE user_id = ?",
                (action_cost, user_id),
            )

    def apply_dump(self, user_id: int, village_id: int) -> Dict[str, int]:
        with self.conn:
            rows = self.conn.execute(
                "SELECT item, quantity FROM character_inventory WHERE user_id = ? AND quantity > 0",
                (user_id,),
            ).fetchall()
            transferred: Dict[str, int] = {str(r["item"]): int(r["quantity"]) for r in rows}
            for item, qty in transferred.items():
                self.conn.execute(
                    """
                    INSERT INTO village_inventory (village_id, item, quantity)
                    VALUES (?, ?, ?)
                    ON CONFLICT(village_id, item) DO UPDATE SET quantity = quantity + excluded.quantity
                    """,
                    (village_id, item, qty),
                )
            self.conn.execute("DELETE FROM character_inventory WHERE user_id = ?", (user_id,))
            return transferred

    def apply_craft(
        self,
        user_id: int,
        village_id: int,
        ingredients: Dict[str, int],
        output_item: str,
        output_qty: int,
        action_cost: int,
    ) -> None:
        with self.conn:
            for item, qty in ingredients.items():
                self.conn.execute(
                    "UPDATE village_inventory SET quantity = quantity - ? WHERE village_id = ? AND item = ?",
                    (qty, village_id, item),
                )
                self.conn.execute(
                    "DELETE FROM village_inventory WHERE village_id = ? AND item = ? AND quantity <= 0",
                    (village_id, item),
                )
            self.conn.execute(
                """
                INSERT INTO village_inventory (village_id, item, quantity)
                VALUES (?, ?, ?)
                ON CONFLICT(village_id, item) DO UPDATE SET quantity = quantity + excluded.quantity
                """,
                (village_id, output_item, output_qty),
            )
            self.conn.execute(
                "UPDATE characters SET actions = actions - ? WHERE user_id = ?",
                (action_cost, user_id),
            )

    def apply_reflect_result(
        self,
        user_id: int,
        village_id: int,
        tech_id: str,
        discovered: bool,
        new_attempts: int,
        action_cost: int = 1,
    ) -> None:
        with self.conn:
            if discovered:
                self.conn.execute(
                    "INSERT OR IGNORE INTO village_technologies (village_id, tech_id) VALUES (?, ?)",
                    (village_id, tech_id),
                )
                self.conn.execute(
                    "UPDATE villages SET reflect_attempts = 0 WHERE id = ?",
                    (village_id,),
                )
            else:
                self.conn.execute(
                    "UPDATE villages SET reflect_attempts = ? WHERE id = ?",
                    (new_attempts, village_id),
                )
            self.conn.execute(
                "UPDATE characters SET actions = actions - ? WHERE user_id = ?",
                (action_cost, user_id),
            )

    def delete_characters_batch(self, user_ids: List[int]) -> None:
        if not user_ids:
            return
        with self.conn:
            self.conn.executemany(
                "DELETE FROM characters WHERE user_id = ?",
                [(uid,) for uid in user_ids],
            )
