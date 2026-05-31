"""Skill system with index + content lazy loading.

Index: lightweight metadata (name, description, tags, file path)
Content: loaded on demand from skill files
"""

import json
import threading
from pathlib import Path


class SkillRegistry:
    def __init__(self, skill_dir: str):
        self.skill_dir = Path(skill_dir)
        self.skill_dir.mkdir(parents=True, exist_ok=True)
        self._index: dict[str, dict] = {}
        self._content_cache: dict[str, str] = {}
        self._lock = threading.Lock()
        self._build_index()

    def _build_index(self):
        for fp in self.skill_dir.glob("*.md"):
            name = fp.stem
            # Read first line as description
            try:
                first_line = fp.read_text(encoding="utf-8").splitlines()[0]
                desc = first_line.lstrip("# ").strip()
            except (OSError, IndexError):
                desc = ""
            self._index[name] = {
                "name": name,
                "description": desc,
                "path": str(fp),
                "tags": name.split("_"),
            }

    def list_skills(self) -> list[dict]:
        return [
            {"name": v["name"], "description": v["description"], "tags": v["tags"]}
            for v in self._index.values()
        ]

    def get_content(self, skill_name: str) -> str | None:
        if skill_name in self._content_cache:
            return self._content_cache[skill_name]
        meta = self._index.get(skill_name)
        if not meta:
            return None
        try:
            content = Path(meta["path"]).read_text(encoding="utf-8")
            with self._lock:
                self._content_cache[skill_name] = content
            return content
        except OSError:
            return None

    def search(self, query: str) -> list[dict]:
        query = query.lower()
        results = []
        for v in self._index.values():
            if (query in v["name"].lower()
                    or query in v["description"].lower()
                    or any(query in t for t in v["tags"])):
                results.append({
                    "name": v["name"], "description": v["description"],
                    "tags": v["tags"]})
        return results

    def reload(self):
        with self._lock:
            self._index.clear()
            self._content_cache.clear()
        self._build_index()
