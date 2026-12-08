#!/usr/bin/env python3
"""Antigravity Usage Dashboard MCP Server (MCP Apps / SEP-1865)."""

from __future__ import annotations

import argparse
from collections import defaultdict
import csv
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import time
from typing import Any
from urllib.parse import unquote, urlparse

APP_URI = "ui://usage-dashboard/app.html"
SERVER_NAME = "usage-dashboard"
SERVER_VERSION = "2.0.0"

PEAK_CONTEXT_WARN_THRESHOLD = 150_000

USER_REQ_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)
TAG_RE = re.compile(r"<[^>]+>")
SEMVER_RE = re.compile(r"v?(\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?)")
WIN_URI_LEADING_SLASH_RE = re.compile(r"^/([A-Za-z]:)")

_VERSION_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}
_VERSION_CACHE_TTL_SEC = 300.0

SOURCE_LABELS = {
    "app": "桌面主程式",
    "cli": "agy CLI",
    "ide": "Antigravity IDE",
}

ACTOR_LABELS = {
    "main": "主對話",
    "subagent": "子代理",
}

MODEL_TOKEN_CASING = {
    "gemini": "Gemini",
    "claude": "Claude",
    "gpt": "GPT",
    "o1": "o1",
    "o3": "o3",
    "o4": "o4",
    "flash": "Flash",
    "pro": "Pro",
    "lite": "Lite",
    "ultra": "Ultra",
    "nano": "Nano",
    "carbon": "Carbon",
    "hydrogen": "Hydrogen",
    "sonnet": "Sonnet",
    "opus": "Opus",
    "haiku": "Haiku",
    "exp": "Exp",
    "preview": "Preview",
}

EFFORT_SUFFIXES = {
    "minimal": "Minimal",
    "low": "Low",
    "medium": "Medium",
    "high": "High",
    "max": "Max",
    "thinking": "Thinking",
}


def format_model_display_name(model_id: str) -> str:
    """Convert raw model ID such as 'gemini-4-carbon-medium' into 'Gemini 4 Carbon (Medium)'."""
    raw = (model_id or "").strip()
    if not raw or raw == "unknown":
        return "未知模型"

    parts = [p for p in raw.split("-") if p]
    if not parts:
        return raw

    suffix_labels: list[str] = []
    while len(parts) > 1 and parts[-1].lower() in EFFORT_SUFFIXES:
        suffix_labels.insert(0, EFFORT_SUFFIXES[parts.pop().lower()])

    formatted_parts: list[str] = []
    for p in parts:
        low = p.lower()
        if low in MODEL_TOKEN_CASING:
            formatted_parts.append(MODEL_TOKEN_CASING[low])
        elif re.fullmatch(r"\d+(?:\.\d+)?", p):
            formatted_parts.append(p)
        else:
            formatted_parts.append(p.capitalize())

    base_name = " ".join(formatted_parts) if formatted_parts else raw
    if suffix_labels:
        return f"{base_name} ({' / '.join(suffix_labels)})"
    return base_name


def estimate_turn_cost(
    model_id: str,
    in_tok: int,
    cache_tok: int,
    out_tok: int,
) -> tuple[float, float]:
    """Return (actual_estimated_usd, uncached_equivalent_usd) for a single turn."""
    low = (model_id or "").lower()
    if "flash" in low or "lite" in low:
        in_rate = 0.30 / 1_000_000.0
        cache_rate = 0.03 / 1_000_000.0
        out_rate = 2.50 / 1_000_000.0
    else:
        in_rate = 1.25 / 1_000_000.0
        cache_rate = 0.125 / 1_000_000.0
        out_rate = 10.00 / 1_000_000.0

    actual_usd = (in_tok * in_rate) + (cache_tok * cache_rate) + (out_tok * out_rate)
    uncached_usd = ((in_tok + cache_tok) * in_rate) + (out_tok * out_rate)
    return (actual_usd, uncached_usd)


def _detect_agy_cli() -> tuple[str, str]:
    """Find the agy CLI binary cross-platform and return (version, path)."""
    candidates: list[Path] = []
    is_win = os.name == "nt"

    for cmd_name in ("agy", "agy.exe", "agy.cmd") if is_win else ("agy",):
        which_path = shutil.which(cmd_name)
        if which_path:
            candidates.append(Path(which_path))

    home = Path.home()
    if is_win:
        local_app_data = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
        app_data = Path(os.environ.get("APPDATA") or (home / "AppData" / "Roaming"))
        prog_files = Path(os.environ.get("PROGRAMFILES") or r"C:\Program Files")
        win_dirs = [
            local_app_data / "Programs" / "Antigravity" / "bin",
            local_app_data / "Programs" / "antigravity" / "bin",
            local_app_data / "Antigravity" / "bin",
            local_app_data / "Microsoft" / "WinGet" / "Links",
            app_data / "Antigravity" / "bin",
            home / ".local" / "bin",
            home / ".gemini" / "antigravity" / "bin",
            prog_files / "Antigravity" / "bin",
        ]
        for d in win_dirs:
            for exe in ("agy.exe", "agy.cmd", "agy.bat"):
                candidates.append(d / exe)
    else:
        candidates.extend(
            [
                home / ".local" / "bin" / "agy",
                home / ".config" / "Antigravity" / "bin" / "agy",
                home / ".gemini" / "antigravity" / "bin" / "agy",
                home / "bin" / "agy",
                Path("/opt/homebrew/bin/agy"),
                Path("/usr/local/bin/agy"),
                Path("/usr/bin/agy"),
                Path("/Applications/Antigravity.app/Contents/Resources/app/bin/agy"),
            ]
        )

    seen: set[str] = set()
    for cand in candidates:
        cand_str = str(cand)
        if cand_str in seen:
            continue
        seen.add(cand_str)
        if not cand.is_file():
            continue
        if not is_win and not os.access(cand, os.X_OK):
            continue
        try:
            proc = subprocess.run(
                [cand_str, "--version"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=2.5,
                check=False,
            )
            raw_out = (proc.stdout or proc.stderr or "").strip()
            if proc.returncode == 0 and raw_out:
                m = SEMVER_RE.search(raw_out)
                ver = m.group(1) if m else raw_out.splitlines()[0].strip()
                return (ver, cand_str)
        except Exception:
            continue
    return ("", "")


def _detect_app_version(ls_version: str) -> str:
    """Read Antigravity desktop version from static app.asar header, falling back to ls_version."""
    home = Path.home()
    asar_candidates: list[Path] = [
        home / ".local" / "share" / "antigravity" / "app" / "resources" / "app.asar",
        Path("/opt/Antigravity/resources/app.asar"),
        Path("/usr/share/antigravity/resources/app.asar"),
        Path("/Applications/Antigravity.app/Contents/Resources/app.asar"),
        home / "Applications" / "Antigravity.app" / "Contents" / "Resources" / "app.asar",
    ]
    if os.name == "nt":
        local_app_data = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
        prog_files = Path(os.environ.get("PROGRAMFILES") or r"C:\Program Files")
        asar_candidates.extend(
            [
                local_app_data / "Programs" / "antigravity" / "resources" / "app.asar",
                local_app_data / "Programs" / "Antigravity" / "resources" / "app.asar",
                local_app_data / "Programs" / "Antigravity" / "app" / "resources" / "app.asar",
                prog_files / "Antigravity" / "resources" / "app.asar",
            ]
        )

    for asar_path in asar_candidates:
        if not asar_path.is_file():
            continue
        try:
            with asar_path.open("rb") as fh:
                prefix = fh.read(16)
                if len(prefix) == 16:
                    header_size = struct.unpack("<I", prefix[12:16])[0]
                    if 0 < header_size < 16 * 1024 * 1024:
                        header_bytes = fh.read(header_size)
                        header = json.loads(
                            header_bytes.decode("utf-8", errors="ignore").rstrip("\x00")
                        )
                        pkg_info = (header.get("files") or {}).get("package.json")
                        if isinstance(pkg_info, dict) and "offset" in pkg_info and "size" in pkg_info:
                            base = 16 + header_size
                            base += (4 - (base % 4)) % 4
                            fh.seek(base + int(pkg_info["offset"]))
                            pkg = json.loads(fh.read(int(pkg_info["size"])).decode("utf-8"))
                            ver = str(pkg.get("version") or "").strip()
                            if ver:
                                return ver
        except Exception:
            continue

    if ls_version:
        m = SEMVER_RE.search(ls_version)
        if m:
            return m.group(1)
    return ""


def get_version_info() -> dict[str, str]:
    """Return cached local agy CLI, Antigravity app, LS, and dashboard versions."""
    now_mono = time.monotonic()
    cached = _VERSION_CACHE.get("data")
    if cached is not None and (now_mono - float(_VERSION_CACHE.get("ts") or 0.0)) < _VERSION_CACHE_TTL_SEC:
        return dict(cached)

    agy_version, agy_path = _detect_agy_cli()
    ls_version = os.environ.get("ANTIGRAVITY_LS_VERSION", "").strip()
    app_version = _detect_app_version(ls_version)

    info = {
        "agyVersion": agy_version,
        "agyPath": agy_path,
        "appVersion": app_version,
        "lsVersion": ls_version,
        "dashboardVersion": SERVER_VERSION,
    }
    _VERSION_CACHE["ts"] = now_mono
    _VERSION_CACHE["data"] = info
    return dict(info)


def get_gemini_roots() -> list[Path]:
    env_dir = os.environ.get("ANTIGRAVITY_BRAIN_DIR")
    if env_dir:
        p = Path(env_dir).expanduser()
        return [p.parent if p.name == "brain" else p]
    gemini_home = Path.home() / ".gemini"
    roots: list[Path] = []
    for name in ("antigravity", "antigravity-cli", "antigravity-ide"):
        candidate = gemini_home / name
        if candidate.exists() and candidate.is_dir():
            roots.append(candidate)
    if gemini_home.exists():
        for child in sorted(gemini_home.iterdir()):
            if (
                child.is_dir()
                and child.name.startswith("antigravity")
                and child not in roots
            ):
                roots.append(child)
    return roots


def get_ui_html_path() -> Path:
    env_html = os.environ.get("USAGE_DASHBOARD_HTML")
    if env_html:
        return Path(env_html).expanduser()
    return Path(__file__).resolve().parent.parent / "ui" / "app.html"


def parse_iso_local(ts: str | None) -> datetime | None:
    if not ts or not isinstance(ts, str):
        return None
    try:
        normalized = ts.replace("Z", "+00:00")
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            return dt.astimezone()
        return dt.astimezone()
    except Exception:
        return None


def extract_title(content: Any) -> str:
    if not isinstance(content, str) or not content.strip():
        return ""
    match = USER_REQ_RE.search(content)
    text = match.group(1) if match else content
    text = TAG_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > 72:
        return text[:71] + "…"
    return text


def _normalize_fs_path(raw_path: str) -> str:
    p = WIN_URI_LEADING_SLASH_RE.sub(r"\1", raw_path)
    p = p.replace("\\", "/").rstrip("/")
    return p


def resolve_project_info(
    project_id: str,
    workspace_uris_raw: str,
    source_root: str,
) -> tuple[str, str]:
    """Return (project_key, display_name)."""
    uris: list[str] = []
    if workspace_uris_raw:
        try:
            parsed = json.loads(workspace_uris_raw)
            if isinstance(parsed, list):
                uris = [str(u) for u in parsed if u]
        except Exception:
            pass

    home_norm = _normalize_fs_path(str(Path.home())).lower()
    for uri in uris:
        try:
            raw_p = unquote(urlparse(uri).path) if uri.startswith("file://") else uri
            p = _normalize_fs_path(raw_p)
            if p and p.lower() != home_norm:
                base = p.rsplit("/", 1)[-1]
                if base:
                    return (f"ws:{p}", base)
        except Exception:
            continue

    pid = (project_id or "").strip()
    if pid and pid not in ("outside-of-project", "default-cli-project"):
        return (f"proj:{pid}", pid)

    if pid == "default-cli-project" or source_root == "antigravity-cli":
        if uris:
            return ("proj:default-cli-project", "CLI 專案 (~)")
        return ("proj:default-cli-project", "預設 CLI 專案")

    return ("proj:outside-of-project", "全域對話（未歸屬專案）")


def load_conversation_metadata(roots: list[Path]) -> dict[str, dict[str, Any]]:
    """Read conversation titles, workspace_uris, source, and parent/subagent info from SQLite DBs."""
    meta: dict[str, dict[str, Any]] = {}
    for root in roots:
        db_path = root / "conversation_summaries.db"
        if not db_path.exists():
            continue
        try:
            db_uri = db_path.resolve().as_uri() + "?mode=ro"
            conn = sqlite3.connect(db_uri, uri=True, timeout=2.0)
            cur = conn.cursor()

            parent_map: dict[str, str] = {}
            try:
                for cid, pid in cur.execute(
                    "SELECT conversation_id, parent_id FROM conversation_parents"
                ).fetchall():
                    if cid and pid:
                        parent_map[str(cid)] = str(pid)
            except Exception:
                pass

            extended = True
            try:
                rows = cur.execute(
                    "SELECT conversation_id, title, workspace_uris, project_id, "
                    "source, agent_name, parent_conversation_id, nesting_depth "
                    "FROM conversation_summaries"
                ).fetchall()
            except Exception:
                extended = False
                rows = cur.execute(
                    "SELECT conversation_id, title, workspace_uris, project_id "
                    "FROM conversation_summaries"
                ).fetchall()
            conn.close()

            for row in rows:
                if extended:
                    cid, title, ws_uris, pid, db_src, agent_name, parent_cid, nesting_depth = row
                else:
                    cid, title, ws_uris, pid = row
                    db_src, agent_name, parent_cid, nesting_depth = "", "", "", 0
                if not cid:
                    continue
                parent_id = (parent_cid or parent_map.get(cid, "") or "").strip()
                existing = meta.get(cid)
                if existing is None or (
                    (not existing.get("title") and title)
                    or (not existing.get("workspace_uris") and ws_uris)
                    or (not existing.get("project_id") and pid)
                    or (not existing.get("parent_id") and parent_id)
                ):
                    meta[cid] = {
                        "title": (title or (existing or {}).get("title") or "").strip(),
                        "workspace_uris": ws_uris or (existing or {}).get("workspace_uris") or "",
                        "project_id": pid or (existing or {}).get("project_id") or "",
                        "db_source": (db_src or (existing or {}).get("db_source") or "").strip(),
                        "agent_name": (agent_name or (existing or {}).get("agent_name") or "").strip(),
                        "parent_id": parent_id or (existing or {}).get("parent_id") or "",
                        "nesting_depth": int(nesting_depth or (existing or {}).get("nesting_depth") or 0),
                        "source_root": root.name,
                    }
        except Exception as exc:
            sys.stderr.write(f"[usage-dashboard] Warning reading {db_path}: {exc}\n")
            sys.stderr.flush()
    return meta


def classify_conversation_origin(
    root_name: str,
    project_id: str,
    cmeta: dict[str, Any],
) -> tuple[str, str]:
    """Return (env_source, actor_type) where env_source in {'app','cli','ide'} and actor_type in {'main','subagent'}."""
    db_src = str(cmeta.get("db_source") or "").lower()
    if root_name == "antigravity-cli" or project_id == "default-cli-project" or "cli" in db_src:
        env_source = "cli"
    elif root_name == "antigravity-ide" or "ide" in db_src:
        env_source = "ide"
    else:
        env_source = "app"

    is_subagent = bool(
        cmeta.get("parent_id")
        or int(cmeta.get("nesting_depth") or 0) > 0
        or cmeta.get("agent_name")
    )
    actor_type = "subagent" if is_subagent else "main"
    return (env_source, actor_type)


def matches_source_filter(source_filter: str, env_source: str, actor_type: str) -> bool:
    sf = (source_filter or "").strip().lower()
    if not sf:
        return True
    if sf in ("app", "cli", "ide"):
        return env_source == sf
    if sf in ("main", "subagent"):
        return actor_type == sf
    return True


def load_settings(data_dir: Path) -> dict[str, Any]:
    settings_path = data_dir / "settings.json"
    defaults: dict[str, Any] = {
        "dailyTokenBudget": 0,
        "weeklyTokenBudget": 0,
        "monthlyTokenBudget": 0,
    }
    if not settings_path.exists():
        return defaults
    try:
        raw = json.loads(settings_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            defaults.update(raw)
    except Exception:
        pass
    return defaults


def save_settings(data_dir: Path, updates: dict[str, Any]) -> dict[str, Any]:
    data_dir.mkdir(parents=True, exist_ok=True)
    current = load_settings(data_dir)
    for key in ("dailyTokenBudget", "weeklyTokenBudget", "monthlyTokenBudget"):
        if key in updates:
            try:
                val = int(updates[key])
                current[key] = max(0, val)
            except (TypeError, ValueError):
                pass
    settings_path = data_dir / "settings.json"
    settings_path.write_text(
        json.dumps(current, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return current


def compute_reset_countdowns(now_local: datetime) -> dict[str, Any]:
    next_midnight = (now_local + timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    daily_rem_sec = max(0, int((next_midnight - now_local).total_seconds()))

    days_until_monday = (7 - now_local.weekday()) % 7
    if days_until_monday == 0:
        days_until_monday = 7
    next_monday = (now_local + timedelta(days=days_until_monday)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    weekly_rem_sec = max(0, int((next_monday - now_local).total_seconds()))

    if now_local.month == 12:
        next_month = now_local.replace(
            year=now_local.year + 1, month=1, day=1, hour=0, minute=0, second=0, microsecond=0
        )
    else:
        next_month = now_local.replace(
            month=now_local.month + 1, day=1, hour=0, minute=0, second=0, microsecond=0
        )
    monthly_rem_sec = max(0, int((next_month - now_local).total_seconds()))

    start_of_day = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    elapsed_hours_today = max(0.25, (now_local - start_of_day).total_seconds() / 3600.0)
    days_in_month = (next_month - now_local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)).days

    return {
        "dailyResetSeconds": daily_rem_sec,
        "weeklyResetSeconds": weekly_rem_sec,
        "monthlyResetSeconds": monthly_rem_sec,
        "elapsedHoursToday": round(elapsed_hours_today, 2),
        "daysElapsedInMonth": now_local.day,
        "daysInMonth": days_in_month,
    }


def _pct_delta(curr: int, prev: int) -> float | None:
    if prev <= 0:
        return None
    return round(((curr - prev) / prev) * 100.0, 1)


def _empty_bucket() -> dict[str, int]:
    return {"input": 0, "cacheRead": 0, "output": 0, "netNew": 0, "total": 0, "turns": 0}


def collect_usage(
    data_dir: Path,
    days: int = 0,
    model_filter: str = "",
    project_filter: str = "",
    source_filter: str = "",
    search_query: str = "",
    max_conversations: int = 250,
) -> dict[str, Any]:
    roots = get_gemini_roots()
    conv_meta = load_conversation_metadata(roots)

    now_local = datetime.now().astimezone()
    today_str = now_local.strftime("%Y-%m-%d")
    yesterday_dt = now_local - timedelta(days=1)
    yesterday_str = yesterday_dt.strftime("%Y-%m-%d")
    now_time = now_local.time()

    week_start_dt = (now_local - timedelta(days=now_local.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    week_start_str = week_start_dt.strftime("%Y-%m-%d")
    prev_week_start_dt = week_start_dt - timedelta(days=7)
    prev_week_end_dt = now_local - timedelta(days=7)

    month_start_str = now_local.replace(day=1).strftime("%Y-%m-%d")
    last7_start_str = (now_local - timedelta(days=6)).strftime("%Y-%m-%d")
    prev7_start_str = (now_local - timedelta(days=13)).strftime("%Y-%m-%d")
    prev7_end_str = (now_local - timedelta(days=7)).strftime("%Y-%m-%d")

    current_hour_floor = now_local.replace(minute=0, second=0, microsecond=0)
    recent24_start = current_hour_floor - timedelta(hours=23)
    recent24_keys = [
        (recent24_start + timedelta(hours=i)).strftime("%Y-%m-%d %H:00")
        for i in range(24)
    ]
    recent24_buckets: dict[str, dict[str, int]] = {k: _empty_bucket() for k in recent24_keys}
    clock24_buckets: dict[int, dict[str, int]] = {h: _empty_bucket() for h in range(24)}

    cutoff_date: str | None = None
    if days and days > 0:
        start_dt = now_local - timedelta(days=days - 1)
        cutoff_date = start_dt.strftime("%Y-%m-%d")

    total_input = 0
    total_cache_read = 0
    total_output = 0
    total_turns = 0
    total_thinking_turns = 0
    total_user_messages = 0
    total_tool_calls = 0
    total_cost_usd = 0.0
    total_uncached_cost_usd = 0.0
    global_peak_context = 0

    # Quota & comparison totals (respect project/model/source filters, ignore `days` filter)
    today_tokens = 0
    yesterday_tokens = 0
    yesterday_same_time_tokens = 0
    week_tokens = 0
    prev_week_same_span_tokens = 0
    month_tokens = 0
    last7_tokens = 0
    prev7_tokens = 0

    available_models: set[str] = set()
    available_projects: dict[str, str] = {}

    by_model: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "input": 0,
            "cacheRead": 0,
            "output": 0,
            "netNew": 0,
            "total": 0,
            "turns": 0,
            "thinkingTurns": 0,
            "costUsd": 0.0,
            "uncachedCostUsd": 0.0,
        }
    )
    by_project: dict[str, dict[str, Any]] = {}
    by_date: dict[str, dict[str, int]] = defaultdict(_empty_bucket)
    by_source: dict[str, dict[str, int]] = {
        k: {"tokens": 0, "netNew": 0, "turns": 0, "conversations": 0}
        for k in SOURCE_LABELS
    }
    by_actor: dict[str, dict[str, int]] = {
        k: {"tokens": 0, "netNew": 0, "turns": 0, "conversations": 0}
        for k in ACTOR_LABELS
    }

    tool_counts: dict[str, int] = defaultdict(int)
    conversations: list[dict[str, Any]] = []
    seen_conv_ids: set[str] = set()

    for root in roots:
        brain_dir = root / "brain"
        if not brain_dir.exists() or not brain_dir.is_dir():
            continue

        for conv_dir in brain_dir.iterdir():
            if not conv_dir.is_dir():
                continue
            conv_id = conv_dir.name
            if conv_id in seen_conv_ids:
                continue

            logs_dir = conv_dir / ".system_generated" / "logs"
            transcript = logs_dir / "transcript.jsonl"
            if not transcript.exists():
                transcript = logs_dir / "transcript_full.jsonl"
            if not transcript.exists():
                continue

            seen_conv_ids.add(conv_id)

            cmeta = conv_meta.get(conv_id, {})
            proj_key, proj_name = resolve_project_info(
                cmeta.get("project_id", ""),
                cmeta.get("workspace_uris", ""),
                root.name,
            )
            available_projects[proj_key] = proj_name

            env_source, actor_type = classify_conversation_origin(
                root.name,
                cmeta.get("project_id", ""),
                cmeta,
            )
            source_ok = matches_source_filter(source_filter, env_source, actor_type)

            conv_title = cmeta.get("title", "")
            conv_input = 0
            conv_cache = 0
            conv_output = 0
            conv_turns = 0
            conv_thinking_turns = 0
            conv_tool_calls = 0
            conv_subagent_calls = 0
            conv_peak_context = 0
            conv_cost_usd = 0.0
            conv_uncached_cost_usd = 0.0
            conv_models: set[str] = set()
            conv_last_dt: datetime | None = None
            conv_matched = False

            try:
                with transcript.open("r", encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            rec = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(rec, dict):
                            continue

                        rec_type = rec.get("type", "")
                        dt = parse_iso_local(rec.get("created_at"))
                        date_str = dt.strftime("%Y-%m-%d") if dt else None

                        if rec_type == "USER_INPUT" and not conv_title:
                            conv_title = extract_title(rec.get("content"))

                        in_tok = int(rec.get("input_tokens") or 0)
                        cache_tok = int(rec.get("cache_read_tokens") or 0)
                        out_tok = int(rec.get("output_tokens") or 0)
                        model_name = rec.get("model") or ""
                        tcalls = rec.get("tool_calls")
                        has_thinking = bool(str(rec.get("thinking") or "").strip())

                        if model_name:
                            available_models.add(model_name)

                        if not source_ok:
                            continue
                        if project_filter and proj_key != project_filter:
                            continue

                        row_net_new = in_tok + out_tok
                        row_total = in_tok + cache_tok + out_tok

                        # Quota, comparisons, and recent-24h window ignore `days` filter
                        if (not model_filter or model_name == model_filter) and dt and date_str:
                            if row_total > 0:
                                if date_str == today_str:
                                    today_tokens += row_total
                                elif date_str == yesterday_str:
                                    yesterday_tokens += row_total
                                    if dt.time() <= now_time:
                                        yesterday_same_time_tokens += row_total

                                if date_str >= week_start_str:
                                    week_tokens += row_total
                                elif prev_week_start_dt <= dt <= prev_week_end_dt:
                                    prev_week_same_span_tokens += row_total

                                if date_str >= month_start_str:
                                    month_tokens += row_total
                                if date_str >= last7_start_str:
                                    last7_tokens += row_total
                                elif prev7_start_str <= date_str <= prev7_end_str:
                                    prev7_tokens += row_total

                            hour_key = dt.strftime("%Y-%m-%d %H:00")
                            if hour_key in recent24_buckets and (
                                row_total > 0 or rec_type == "PLANNER_RESPONSE"
                            ):
                                rb = recent24_buckets[hour_key]
                                rb["input"] += in_tok
                                rb["cacheRead"] += cache_tok
                                rb["output"] += out_tok
                                rb["netNew"] += row_net_new
                                rb["total"] += row_total
                                rb["turns"] += 1

                        if cutoff_date and date_str and date_str < cutoff_date:
                            continue

                        if rec_type == "USER_INPUT":
                            total_user_messages += 1

                        has_usage = (
                            in_tok > 0
                            or cache_tok > 0
                            or out_tok > 0
                            or rec_type == "PLANNER_RESPONSE"
                        )
                        if not has_usage:
                            continue

                        if model_filter and model_name != model_filter:
                            continue

                        conv_matched = True
                        turn_ctx = in_tok + cache_tok
                        if turn_ctx > conv_peak_context:
                            conv_peak_context = turn_ctx
                        if turn_ctx > global_peak_context:
                            global_peak_context = turn_ctx

                        turn_cost, turn_uncached = estimate_turn_cost(
                            model_name, in_tok, cache_tok, out_tok
                        )
                        total_cost_usd += turn_cost
                        total_uncached_cost_usd += turn_uncached
                        conv_cost_usd += turn_cost
                        conv_uncached_cost_usd += turn_uncached

                        total_input += in_tok
                        total_cache_read += cache_tok
                        total_output += out_tok
                        total_turns += 1
                        if has_thinking:
                            total_thinking_turns += 1
                            conv_thinking_turns += 1

                        conv_input += in_tok
                        conv_cache += cache_tok
                        conv_output += out_tok
                        conv_turns += 1
                        if model_name:
                            conv_models.add(model_name)
                        if dt and (conv_last_dt is None or dt > conv_last_dt):
                            conv_last_dt = dt

                        m_key = model_name or "unknown"
                        bm = by_model[m_key]
                        bm["input"] += in_tok
                        bm["cacheRead"] += cache_tok
                        bm["output"] += out_tok
                        bm["netNew"] += row_net_new
                        bm["total"] += row_total
                        bm["turns"] += 1
                        if has_thinking:
                            bm["thinkingTurns"] += 1
                        bm["costUsd"] += turn_cost
                        bm["uncachedCostUsd"] += turn_uncached

                        if date_str:
                            bd = by_date[date_str]
                            bd["input"] += in_tok
                            bd["cacheRead"] += cache_tok
                            bd["output"] += out_tok
                            bd["netNew"] += row_net_new
                            bd["total"] += row_total
                            bd["turns"] += 1

                        if dt:
                            cb = clock24_buckets[dt.hour]
                            cb["input"] += in_tok
                            cb["cacheRead"] += cache_tok
                            cb["output"] += out_tok
                            cb["netNew"] += row_net_new
                            cb["total"] += row_total
                            cb["turns"] += 1

                        if isinstance(tcalls, list):
                            for tc in tcalls:
                                if isinstance(tc, dict) and tc.get("name"):
                                    tname = str(tc["name"])
                                    tool_counts[tname] += 1
                                    total_tool_calls += 1
                                    conv_tool_calls += 1
                                    if tname == "invoke_subagent":
                                        conv_subagent_calls += 1
            except OSError:
                continue

            if conv_matched:
                conv_net_new = conv_input + conv_output
                conv_total = conv_input + conv_cache + conv_output
                conv_avg_turn = int(round(conv_total / conv_turns)) if conv_turns > 0 else 0
                last_iso = conv_last_dt.isoformat() if conv_last_dt else ""

                bs = by_source[env_source]
                bs["tokens"] += conv_total
                bs["netNew"] += conv_net_new
                bs["turns"] += conv_turns
                bs["conversations"] += 1

                ba = by_actor[actor_type]
                ba["tokens"] += conv_total
                ba["netNew"] += conv_net_new
                ba["turns"] += conv_turns
                ba["conversations"] += 1

                conversations.append(
                    {
                        "id": conv_id,
                        "title": conv_title or f"對話 {conv_id[:8]}",
                        "projectKey": proj_key,
                        "projectName": proj_name,
                        "source": root.name,
                        "envSource": env_source,
                        "envSourceLabel": SOURCE_LABELS.get(env_source, env_source),
                        "actorType": actor_type,
                        "actorLabel": ACTOR_LABELS.get(actor_type, actor_type),
                        "agentName": cmeta.get("agent_name", ""),
                        "subagentCalls": conv_subagent_calls,
                        "models": sorted(conv_models),
                        "modelNames": [format_model_display_name(m) for m in sorted(conv_models)],
                        "input": conv_input,
                        "cacheRead": conv_cache,
                        "output": conv_output,
                        "netNew": conv_net_new,
                        "total": conv_total,
                        "turns": conv_turns,
                        "thinkingTurns": conv_thinking_turns,
                        "toolCalls": conv_tool_calls,
                        "peakContext": conv_peak_context,
                        "avgTokensPerTurn": conv_avg_turn,
                        "compactRecommended": conv_peak_context >= PEAK_CONTEXT_WARN_THRESHOLD,
                        "estimatedCostUsd": round(conv_cost_usd, 4),
                        "estimatedSavedUsd": round(max(0.0, conv_uncached_cost_usd - conv_cost_usd), 4),
                        "lastActive": last_iso,
                    }
                )

                bp = by_project.get(proj_key)
                if bp is None:
                    bp = {
                        "key": proj_key,
                        "name": proj_name,
                        "input": 0,
                        "cacheRead": 0,
                        "output": 0,
                        "netNew": 0,
                        "total": 0,
                        "turns": 0,
                        "conversations": 0,
                        "toolCalls": 0,
                        "peakContext": 0,
                        "estimatedCostUsd": 0.0,
                        "lastActive": last_iso,
                    }
                    by_project[proj_key] = bp
                bp["input"] += conv_input
                bp["cacheRead"] += conv_cache
                bp["output"] += conv_output
                bp["netNew"] += conv_net_new
                bp["total"] += conv_total
                bp["turns"] += conv_turns
                bp["conversations"] += 1
                bp["toolCalls"] += conv_tool_calls
                bp["estimatedCostUsd"] = round(bp["estimatedCostUsd"] + conv_cost_usd, 4)
                if conv_peak_context > bp["peakContext"]:
                    bp["peakContext"] = conv_peak_context
                if last_iso and last_iso > bp["lastActive"]:
                    bp["lastActive"] = last_iso

    sq = (search_query or "").strip().lower()
    if sq:
        conversations = [
            c
            for c in conversations
            if sq in c["title"].lower()
            or sq in c["id"].lower()
            or sq in c["projectName"].lower()
            or sq in c["envSourceLabel"].lower()
            or any(sq in m.lower() for m in c["models"])
            or any(sq in mn.lower() for mn in c["modelNames"])
        ]

    total_net_new = total_input + total_output
    total_tokens = total_input + total_cache_read + total_output
    total_prompt_tokens = total_input + total_cache_read
    cache_hit_rate = (
        round((total_cache_read / total_prompt_tokens) * 100.0, 1)
        if total_prompt_tokens > 0
        else 0.0
    )
    saved_usd = max(0.0, total_uncached_cost_usd - total_cost_usd)
    cost_savings_pct = (
        round((saved_usd / total_uncached_cost_usd) * 100.0, 1)
        if total_uncached_cost_usd > 0
        else 0.0
    )
    thinking_rate = (
        round((total_thinking_turns / total_turns) * 100.0, 1) if total_turns > 0 else 0.0
    )
    avg_tokens_per_turn = int(round(total_tokens / total_turns)) if total_turns > 0 else 0
    turns_per_user_msg = (
        round(total_turns / total_user_messages, 2) if total_user_messages > 0 else 0.0
    )
    tools_per_user_msg = (
        round(total_tool_calls / total_user_messages, 2) if total_user_messages > 0 else 0.0
    )
    tools_per_turn = round(total_tool_calls / total_turns, 2) if total_turns > 0 else 0.0
    bloated_count = sum(1 for c in conversations if c["compactRecommended"])

    by_model_list = []
    for k, v in sorted(by_model.items(), key=lambda item: item[1]["total"], reverse=True):
        m_turns = v["turns"]
        m_cost = v["costUsd"]
        m_uncached = v["uncachedCostUsd"]
        by_model_list.append(
            {
                "model": k,
                "displayName": format_model_display_name(k),
                "input": v["input"],
                "cacheRead": v["cacheRead"],
                "output": v["output"],
                "netNew": v["netNew"],
                "total": v["total"],
                "turns": m_turns,
                "thinkingTurns": v["thinkingTurns"],
                "thinkingRate": round((v["thinkingTurns"] / m_turns) * 100.0, 1) if m_turns > 0 else 0.0,
                "estimatedCostUsd": round(m_cost, 4),
                "estimatedSavedUsd": round(max(0.0, m_uncached - m_cost), 4),
            }
        )

    by_project_list = sorted(
        by_project.values(), key=lambda p: p["total"], reverse=True
    )

    by_date_list = [
        {"date": k, **v} for k, v in sorted(by_date.items(), key=lambda item: item[0])
    ]

    by_hour_recent24 = [
        {"key": k, "label": k[11:16], **recent24_buckets[k]} for k in recent24_keys
    ]
    by_hour_clock = [
        {"hour": h, "label": f"{h:02d}:00", **clock24_buckets[h]} for h in range(24)
    ]

    by_source_list = [
        {"key": k, "label": SOURCE_LABELS[k], **by_source[k]}
        for k in ("app", "cli", "ide")
    ]
    by_actor_list = [
        {"key": k, "label": ACTOR_LABELS[k], **by_actor[k]}
        for k in ("main", "subagent")
    ]

    top_tools = [
        {"name": k, "count": v}
        for k, v in sorted(tool_counts.items(), key=lambda item: item[1], reverse=True)[
            :15
        ]
    ]

    conversations.sort(key=lambda c: c["total"], reverse=True)
    returned_convs = (
        conversations[:max_conversations] if max_conversations > 0 else conversations
    )

    settings = load_settings(data_dir)
    countdowns = compute_reset_countdowns(now_local)
    hourly_burn_today = int(round(today_tokens / countdowns["elapsedHoursToday"]))
    projected_today = int(round(hourly_burn_today * 24))
    avg_daily_last7 = int(round(last7_tokens / 7.0))
    projected_month = int(
        round(
            (month_tokens / max(1, countdowns["daysElapsedInMonth"]))
            * countdowns["daysInMonth"]
        )
    )

    if yesterday_same_time_tokens > 0:
        today_vs_yesterday_pct = _pct_delta(today_tokens, yesterday_same_time_tokens)
        today_compare_label = "vs 昨日同時段"
    else:
        today_vs_yesterday_pct = _pct_delta(today_tokens, yesterday_tokens)
        today_compare_label = "vs 昨日全天"

    quota = {
        "todayTokens": today_tokens,
        "yesterdayTokens": yesterday_tokens,
        "yesterdaySameTimeTokens": yesterday_same_time_tokens,
        "todayVsYesterdayPct": today_vs_yesterday_pct,
        "todayCompareLabel": today_compare_label,
        "weekTokens": week_tokens,
        "prevWeekSameSpanTokens": prev_week_same_span_tokens,
        "weekVsPrevWeekPct": _pct_delta(week_tokens, prev_week_same_span_tokens),
        "monthTokens": month_tokens,
        "last7Tokens": last7_tokens,
        "prev7Tokens": prev7_tokens,
        "last7VsPrev7Pct": _pct_delta(last7_tokens, prev7_tokens),
        "hourlyBurnToday": hourly_burn_today,
        "projectedToday": projected_today,
        "avgDailyLast7": avg_daily_last7,
        "projectedMonth": projected_month,
        **countdowns,
    }

    available_projects_list = [
        {"key": k, "name": v}
        for k, v in sorted(available_projects.items(), key=lambda item: item[1])
    ]
    sorted_models = sorted(available_models)
    available_models_list = [
        {"id": m, "name": format_model_display_name(m)} for m in sorted_models
    ]

    return {
        "generatedAt": now_local.isoformat(),
        "todayDate": today_str,
        "scannedRoots": [r.name for r in roots],
        "versionInfo": get_version_info(),
        "filters": {
            "days": days,
            "model": model_filter,
            "project": project_filter,
            "source": source_filter,
            "search": search_query,
        },
        "availableModels": sorted_models,
        "availableModelsList": available_models_list,
        "availableProjects": available_projects_list,
        "settings": settings,
        "quota": quota,
        "summary": {
            "totalTokens": total_tokens,
            "netNewTokens": total_net_new,
            "inputTokens": total_input,
            "cacheReadTokens": total_cache_read,
            "outputTokens": total_output,
            "cacheHitRate": cache_hit_rate,
            "estimatedCostUsd": round(total_cost_usd, 4),
            "uncachedEquivalentCostUsd": round(total_uncached_cost_usd, 4),
            "estimatedSavedUsd": round(saved_usd, 4),
            "effectiveCostSavingsPct": cost_savings_pct,
            "peakContextTokens": global_peak_context,
            "avgTokensPerTurn": avg_tokens_per_turn,
            "bloatedConversations": bloated_count,
            "thinkingTurns": total_thinking_turns,
            "thinkingRate": thinking_rate,
            "turnsPerUserMessage": turns_per_user_msg,
            "toolsPerUserMessage": tools_per_user_msg,
            "toolsPerTurn": tools_per_turn,
            "totalTurns": total_turns,
            "totalConversations": len(conversations),
            "totalProjects": len(by_project_list),
            "totalUserMessages": total_user_messages,
            "totalToolCalls": total_tool_calls,
            "todayTokens": today_tokens,
        },
        "bySource": by_source_list,
        "byActor": by_actor_list,
        "byProject": by_project_list,
        "byModel": by_model_list,
        "byDate": by_date_list,
        "byHourRecent24": by_hour_recent24,
        "byHourClock": by_hour_clock,
        "topTools": top_tools,
        "conversations": returned_convs,
    }


def resolve_export_dir(data_dir: Path, custom_dir: str = "") -> Path:
    if custom_dir:
        p = Path(custom_dir).expanduser()
        p.mkdir(parents=True, exist_ok=True)
        return p
    home = Path.home()
    for candidate in (home / "Downloads", home / "下載"):
        if candidate.exists() and candidate.is_dir():
            return candidate
    fallback = data_dir / "exports"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def export_usage_report(data_dir: Path, args: dict[str, Any]) -> dict[str, Any]:
    fmt = str(args.get("format") or "csv").strip().lower()
    if fmt not in ("csv", "json"):
        fmt = "csv"

    days = int(args.get("days") or 0)
    model_filter = str(args.get("model") or "")
    project_filter = str(args.get("project") or "")
    source_filter = str(args.get("source") or "")
    search_query = str(args.get("search") or "")
    custom_dir = str(args.get("outputDir") or "")

    usage = collect_usage(
        data_dir,
        days=days,
        model_filter=model_filter,
        project_filter=project_filter,
        source_filter=source_filter,
        search_query=search_query,
        max_conversations=0,
    )

    out_dir = resolve_export_dir(data_dir, custom_dir)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_path = out_dir / f"antigravity-usage-{stamp}.{fmt}"

    convs = usage["conversations"]
    if fmt == "json":
        payload = {
            "generatedAt": usage["generatedAt"],
            "versionInfo": usage["versionInfo"],
            "filters": usage["filters"],
            "summary": usage["summary"],
            "quota": usage["quota"],
            "bySource": usage["bySource"],
            "byActor": usage["byActor"],
            "byProject": usage["byProject"],
            "byModel": usage["byModel"],
            "byDate": usage["byDate"],
            "conversations": convs,
        }
        out_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    else:
        with out_path.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                [
                    "對話 ID",
                    "對話標題",
                    "所屬專案",
                    "來源環境",
                    "對話角色",
                    "使用模型",
                    "回應數",
                    "深度思考回合數",
                    "工具呼叫數",
                    "上下文峰值 (Peak Context)",
                    "單輪平均 Token",
                    "新輸入 Token",
                    "快取讀取 Token",
                    "輸出 Token",
                    "淨新 Token",
                    "總 Token (含快取)",
                    "預估等效成本 (USD)",
                    "最後活動時間",
                ]
            )
            for c in convs:
                writer.writerow(
                    [
                        c["id"],
                        c["title"],
                        c["projectName"],
                        c["envSourceLabel"],
                        c["actorLabel"],
                        ", ".join(c["modelNames"] or c["models"]),
                        c["turns"],
                        c["thinkingTurns"],
                        c["toolCalls"],
                        c["peakContext"],
                        c["avgTokensPerTurn"],
                        c["input"],
                        c["cacheRead"],
                        c["output"],
                        c["netNew"],
                        c["total"],
                        c["estimatedCostUsd"],
                        c["lastActive"],
                    ]
                )

    return {
        "filePath": str(out_path),
        "fileUri": out_path.resolve().as_uri(),
        "fileName": out_path.name,
        "format": fmt,
        "rowCount": len(convs),
    }


def format_summary_text(data: dict[str, Any]) -> str:
    s = data["summary"]
    q = data["quota"]
    vi = data.get("versionInfo") or {}
    ver_prefix = f"[agy v{vi['agyVersion']}] " if vi.get("agyVersion") else ""
    return (
        f"{ver_prefix}本機用量統計（涵蓋 {s['totalProjects']} 個專案、{s['totalConversations']} 個對話、{s['totalTurns']} 次回應）："
        f"淨新 {s['netNewTokens']:,} tokens / 含快取總計 {s['totalTokens']:,} tokens"
        f"（快取命中率 {s['cacheHitRate']}%，預估等效 API 約 ${s['estimatedCostUsd']:.2f}、快取省約 ${s['estimatedSavedUsd']:.2f}）；"
        f"今日 {q['todayTokens']:,} / 本週 {q['weekTokens']:,} / 本月 {q['monthTokens']:,} tokens。"
    )


def get_tools_spec() -> list[dict[str, Any]]:
    return [
        {
            "name": "open_usage_dashboard",
            "title": "用量儀表板",
            "description": "開啟本機 Antigravity Token、專案與額度用量儀表板。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "days": {
                        "type": "integer",
                        "description": "統計天數（0 代表全部，1 代表今天，7 代表近 7 天，30 代表近 30 天）",
                    },
                    "model": {
                        "type": "string",
                        "description": "篩選特定模型名稱（留空代表全部模型）",
                    },
                    "project": {
                        "type": "string",
                        "description": "篩選特定專案 key（留空代表全部專案）",
                    },
                    "source": {
                        "type": "string",
                        "description": "篩選來源或角色（app / cli / ide / main / subagent，留空代表全部）",
                    },
                },
            },
            "_meta": {
                "ui": {"resourceUri": APP_URI},
                "com.google.antigravity/ui": {
                    "entrypoints": [
                        {"type": "global", "title": "用量儀表板"},
                        {"type": "aux_pane", "title": "用量儀表板"},
                    ]
                },
            },
        },
        {
            "name": "get_usage_data",
            "description": "取得本機用量、專案與額度統計資料（供儀表板前端篩選與重新整理）",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "days": {"type": "integer"},
                    "model": {"type": "string"},
                    "project": {"type": "string"},
                    "source": {"type": "string"},
                },
            },
            "_meta": {
                "ui": {"visibility": ["app"]},
            },
        },
        {
            "name": "save_usage_settings",
            "description": "儲存儀表板額度上限設定（每日／每週／每月 Token 預算）",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "dailyTokenBudget": {"type": "integer"},
                    "weeklyTokenBudget": {"type": "integer"},
                    "monthlyTokenBudget": {"type": "integer"},
                },
            },
            "_meta": {
                "ui": {"visibility": ["app"]},
            },
        },
        {
            "name": "export_usage_report",
            "description": "將目前篩選後的用量分析與對話明細匯出為本機 CSV 或 JSON 報表檔",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "format": {"type": "string", "enum": ["csv", "json"]},
                    "days": {"type": "integer"},
                    "model": {"type": "string"},
                    "project": {"type": "string"},
                    "source": {"type": "string"},
                    "search": {"type": "string"},
                    "outputDir": {"type": "string"},
                },
            },
            "_meta": {
                "ui": {"visibility": ["app"]},
            },
        },
    ]


def send_response(msg: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def handle_request(req: dict[str, Any], data_dir: Path) -> dict[str, Any] | None:
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params") or {}

    if req_id is None:
        return None

    try:
        if method == "initialize":
            client_version = params.get("protocolVersion", "2025-03-26")
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": client_version,
                    "capabilities": {
                        "tools": {},
                        "resources": {},
                    },
                    "serverInfo": {
                        "name": SERVER_NAME,
                        "version": SERVER_VERSION,
                    },
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "resources/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "resources": [
                        {
                            "uri": APP_URI,
                            "name": "用量儀表板",
                            "description": "本機 Antigravity Token、專案與額度用量儀表板",
                            "mimeType": "text/html;profile=mcp-app",
                            "_meta": {"ui": {"prefersBorder": False}},
                        }
                    ]
                },
            }

        if method == "resources/read":
            uri = params.get("uri")
            if uri != APP_URI:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": f"Unknown resource URI: {uri}"},
                }
            html_path = get_ui_html_path()
            html_text = html_path.read_text(encoding="utf-8")
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "contents": [
                        {
                            "uri": APP_URI,
                            "mimeType": "text/html;profile=mcp-app",
                            "text": html_text,
                            "_meta": {"ui": {"prefersBorder": False}},
                        }
                    ]
                },
            }

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": get_tools_spec()},
            }

        if method == "tools/call":
            tool_name = params.get("name")
            args = params.get("arguments") or {}

            if tool_name in ("open_usage_dashboard", "get_usage_data"):
                days = int(args.get("days") or 0)
                model_filter = str(args.get("model") or "")
                project_filter = str(args.get("project") or "")
                source_filter = str(args.get("source") or "")
                max_convs = 100 if tool_name == "open_usage_dashboard" else 250
                usage = collect_usage(
                    data_dir,
                    days=days,
                    model_filter=model_filter,
                    project_filter=project_filter,
                    source_filter=source_filter,
                    max_conversations=max_convs,
                )
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {"type": "text", "text": format_summary_text(usage)}
                        ],
                        "structuredContent": usage,
                        "isError": False,
                    },
                }

            if tool_name == "save_usage_settings":
                saved = save_settings(data_dir, args)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {"type": "text", "text": "已儲存額度上限設定。"}
                        ],
                        "structuredContent": {"settings": saved},
                        "isError": False,
                    },
                }

            if tool_name == "export_usage_report":
                res = export_usage_report(data_dir, args)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {"type": "text", "text": f"已匯出報表至 {res['filePath']}（共 {res['rowCount']} 筆對話）。"}
                        ],
                        "structuredContent": res,
                        "isError": False,
                    },
                }

            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Unknown tool: {tool_name}"},
            }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
    except Exception as exc:
        sys.stderr.write(f"[usage-dashboard] Error handling {method}: {exc}\n")
        sys.stderr.flush()
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32603, "message": str(exc)},
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="Antigravity Usage Dashboard MCP Server")
    parser.add_argument(
        "--data-dir",
        default=str(Path.home() / ".gemini" / "config" / "plugins" / "usage-dashboard" / "data"),
        help="Persistent data directory for plugin settings",
    )
    args = parser.parse_args()
    data_dir = Path(args.data_dir).expanduser()

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            sys.stderr.write(f"[usage-dashboard] Invalid JSON: {exc}\n")
            sys.stderr.flush()
            continue
        if isinstance(req, dict):
            resp = handle_request(req, data_dir)
            if resp is not None:
                send_response(resp)


if __name__ == "__main__":
    main()
