"""
Kullanıcı Bazlı Rapor Taslakları (Presets) Deposu — SQLite WAL.

Her kullanıcı kendi seçtiği santralleri, grafik/tablo bloklarını ve çıktı
formatlarını isimlendirip kaydedebilir; sonraki girişlerde tek tıkla taslağını
seçip yalnızca tarih aralığını değiştirerek raporunu indirebilir.
"""
from __future__ import annotations

import datetime
import json
import os
import sqlite3
from typing import Any, Dict, List

from config.data_paths import oku_ortak

DB_FILENAME = "report_presets.db"


def get_db_path() -> str:
    return str(oku_ortak(DB_FILENAME))


def _connect() -> sqlite3.Connection:
    db_path = get_db_path()
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_report_presets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            preset_name TEXT NOT NULL,
            plant_mode TEXT NOT NULL DEFAULT 'single',
            plants_json TEXT NOT NULL DEFAULT '[]',
            blocks_json TEXT NOT NULL DEFAULT '[]',
            formats_json TEXT NOT NULL DEFAULT '["PDF","HTML","Excel"]',
            updated_at TEXT NOT NULL,
            UNIQUE(username, preset_name)
        );
        """
    )
    conn.commit()
    return conn


def list_user_presets(username: str) -> List[Dict[str, Any]]:
    """Belirtilen kullanıcıya ait kayıtlı rapor taslaklarını döner."""
    uname = str(username or "").strip().lower()
    if not uname:
        return []
    conn = _connect()
    try:
        rows = conn.execute(
            """
            SELECT id, username, preset_name, plant_mode, plants_json, blocks_json, formats_json, updated_at
            FROM user_report_presets
            WHERE username = ?
            ORDER BY updated_at DESC, preset_name ASC
            """,
            (uname,),
        ).fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            try:
                plants = json.loads(r["plants_json"] or "[]")
            except Exception:
                plants = []
            try:
                blocks = json.loads(r["blocks_json"] or "[]")
            except Exception:
                blocks = []
            try:
                formats = json.loads(r["formats_json"] or '["PDF","HTML","Excel"]')
            except Exception:
                formats = ["PDF", "HTML", "Excel"]
            out.append({
                "id": int(r["id"]),
                "username": r["username"],
                "preset_name": r["preset_name"],
                "plant_mode": r["plant_mode"],
                "plants": plants,
                "blocks": blocks,
                "formats": formats,
                "updated_at": r["updated_at"],
            })
        return out
    finally:
        conn.close()


def save_user_preset(
    username: str,
    preset_name: str,
    plant_mode: str,
    plants: List[str],
    blocks: List[str],
    formats: List[str],
) -> tuple[bool, str]:
    """Kullanıcı taslağını ekler veya aynı adla günceller (UPSERT)."""
    uname = str(username or "").strip().lower()
    pname = str(preset_name or "").strip()
    if not uname:
        return False, "Kullanıcı oturumu bulunamadı."
    if not pname:
        return False, "Taslak adı boş bırakılamaz."
    if not blocks:
        return False, "En az bir rapor/grafik bloğu seçmelisiniz."

    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = _connect()
    try:
        conn.execute(
            """
            INSERT INTO user_report_presets (
                username, preset_name, plant_mode, plants_json, blocks_json, formats_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(username, preset_name) DO UPDATE SET
                plant_mode = excluded.plant_mode,
                plants_json = excluded.plants_json,
                blocks_json = excluded.blocks_json,
                formats_json = excluded.formats_json,
                updated_at = excluded.updated_at
            """,
            (
                uname,
                pname,
                str(plant_mode or "single"),
                json.dumps(list(plants or []), ensure_ascii=False),
                json.dumps(list(blocks or []), ensure_ascii=False),
                json.dumps(list(formats or ["PDF", "HTML", "Excel"]), ensure_ascii=False),
                now_iso,
            ),
        )
        conn.commit()
        return True, f"'{pname}' taslağı kaydedildi."
    except Exception as exc:
        return False, f"Taslak kaydedilemedi: {exc}"
    finally:
        conn.close()


def delete_user_preset(username: str, preset_name: str) -> tuple[bool, str]:
    uname = str(username or "").strip().lower()
    pname = str(preset_name or "").strip()
    if not uname or not pname:
        return False, "Geçersiz taslak bilgisi."
    conn = _connect()
    try:
        cur = conn.execute(
            "DELETE FROM user_report_presets WHERE username = ? AND preset_name = ?",
            (uname, pname),
        )
        conn.commit()
        if cur.rowcount > 0:
            return True, f"'{pname}' taslağı silindi."
        return False, "Silinecek taslak bulunamadı."
    finally:
        conn.close()
