import glob
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_PATH_TRAVERSAL_RE = re.compile(r'[/\\:*?"<>|\x00-\x1f]|\.\.')
def _safe_person_id(person_id: str) -> str:
    if not person_id:
        raise ValueError("person_id不能为空")
    if person_id in {".", ".."}:
        raise ValueError(f"person_id不能是目录占位符: {person_id!r}")
    if _PATH_TRAVERSAL_RE.search(person_id):
        raise ValueError(f"person_id含非法字符: {person_id!r}")
    return person_id
def safe_person_id(person_id: str) -> str:
    return _safe_person_id(person_id)
def _text_lower(value: Any) -> str:
    return value.lower() if isinstance(value, str) else ""
def _coerce_epoch_seconds(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return int(value)
        except (ValueError, OverflowError):
            return None
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            return int(float(raw))
        except (ValueError, OverflowError):
            return None
    return None
logger = logging.getLogger("clone.manager")
PROJECT_ROOT = Path(__file__).parent.parent.absolute()
CLONE_DATA_DIR = PROJECT_ROOT / "data" / "clone"
TRAINING_DATA_DIR = PROJECT_ROOT / "data" / "training"
class CloneDataManager:
    def __init__(self):
        self._contacts_cache: list[dict[str, Any]] | None = None
        self._contacts_cache_time = 0
    def _owner_dir(self, owner: str = "") -> Path:
        if not owner:
            return CLONE_DATA_DIR
        base = CLONE_DATA_DIR
        candidate = base / _safe_person_id(owner)
        try:
            candidate.resolve().relative_to(base.resolve())
        except ValueError as exc:
            raise ValueError(f"owner 路径越界: {owner!r}") from exc
        return candidate
    def get_contacts(self, keyword: str = "",
                     owner: str = "") -> list[dict[str, Any]]:
        contacts = self._get_contacts_from_clone_data(owner)
        if keyword:
            keyword = keyword.lower()
            contacts = [
                c for c in contacts
                if keyword in c.get("username", "").lower()
                or keyword in c.get("display_name", "").lower()
            ]
        return contacts
    def _get_contacts_from_clone_data(self, owner: str = "") -> list[dict[str, Any]]:
        contacts = []
        target_dir = self._owner_dir(owner)
        if target_dir.exists():
            for f in sorted(target_dir.glob("*_raw.json")):
                name = f.name.replace("_raw.json", "")
                try:
                    with open(f, encoding="utf-8") as fh:
                        data = json.load(fh)
                    msg_count = len(data) if isinstance(data, list) else 0
                    contacts.append({
                        "username": name,
                        "display_name": name,
                        "source": "clone_data",
                        "msg_count": msg_count,
                    })
                except Exception:  # noqa: BLE001
                    contacts.append({
                        "username": name,
                        "display_name": name,
                        "source": "clone_data",
                        "msg_count": 0,
                    })
        return contacts
    def list_datasets(self, owner: str = "") -> list[dict[str, Any]]:
        datasets = []  # type: ignore[var-annotated]
        target_dir = self._owner_dir(owner)
        if not target_dir.exists():
            return datasets
        for f in sorted(target_dir.glob("*_raw.json"), key=os.path.getmtime, reverse=True):
            name = f.name.replace("_raw.json", "")
            try:
                with open(f, encoding="utf-8") as fh:
                    data = json.load(fh)
                msg_count = len(data) if isinstance(data, list) else 0
            except Exception:  # noqa: BLE001
                msg_count = 0
            mtime = os.path.getmtime(f)
            style_path = target_dir / f"{name}_style_report.json"
            lora_dir = target_dir / "lora_output"
            datasets.append({
                "person_id": name,
                "person_name": name,
                "source": self._detect_source(name, owner),
                "message_count": msg_count,
                "extracted_at": datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat(),
                "has_style": style_path.exists(),
                "has_lora": lora_dir.exists() and any(lora_dir.iterdir()),
            })
        return datasets
    def has_dataset(self, person_id: str, owner: str = "") -> bool:
        safe_id = _safe_person_id(person_id)
        return (self._owner_dir(owner) / f"{safe_id}_raw.json").exists()
    def count_datasets(self, owner: str = "") -> int:
        target_dir = self._owner_dir(owner)
        if not target_dir.exists():
            return 0
        return sum(1 for _ in target_dir.glob("*_raw.json"))
    def save_dataset(self, person_id: str, conversations: list[dict[str, Any]],
                     owner: str = "") -> str:
        safe_id = _safe_person_id(person_id)
        target_dir = self._owner_dir(owner)
        target_dir.mkdir(parents=True, exist_ok=True)
        raw_path = target_dir / f"{safe_id}_raw.json"
        with open(raw_path, "w", encoding="utf-8") as f:
            json.dump(conversations, f, ensure_ascii=False, indent=2)
        logger.info("已保存克隆数据集: %s (owner=%r, %d 条)", raw_path, owner, len(conversations))
        return safe_id
    def get_dataset_detail(self, person_id: str, page: int = 1, page_size: int = 50,
                           keyword: str = "", date_from: str = "", date_to: str = "",
                           only_user: bool = False, owner: str = "") -> dict[str, Any]:
        safe_id = _safe_person_id(person_id)
        raw_path = self._owner_dir(owner) / f"{safe_id}_raw.json"
        if not raw_path.exists():
            return {"person_id": person_id, "error": "数据集不存在", "conversations": []}
        try:
            with open(raw_path, encoding="utf-8") as f:
                all_convs = json.load(f)
        except Exception:
            logger.exception("Failed to load dataset %s", person_id)
            return {"person_id": person_id, "error": "读取数据集失败", "conversations": []}
        if not isinstance(all_convs, list):
            return {"person_id": person_id, "error": "数据格式错误", "conversations": []}
        all_convs = [c for c in all_convs if isinstance(c, dict)]
        filtered = all_convs
        if keyword:
            kw = keyword.lower()
            filtered = [
                c for c in filtered
                if kw in _text_lower(c.get("user")) or kw in _text_lower(c.get("reply"))
            ]
        if date_from:
            ts_from = self._date_to_ts(date_from)
            filtered = [
                c for c in filtered
                if (ts := _coerce_epoch_seconds(c.get("timestamp"))) is not None
                and ts >= ts_from
            ]
        if date_to:
            ts_to = self._date_to_ts(date_to, end_of_day=True)
            filtered = [
                c for c in filtered
                if (ts := _coerce_epoch_seconds(c.get("timestamp"))) is not None
                and ts <= ts_to
            ]
        if only_user:
            filtered = [c for c in filtered if not c.get("is_self", False)]
        total = len(filtered)
        timestamps = [
            ts for c in filtered
            if (ts := _coerce_epoch_seconds(c.get("timestamp"))) is not None
        ]
        stats = {
            "total": total,
            "date_range": "",
        }
        if timestamps:
            try:
                min_dt = datetime.fromtimestamp(min(timestamps), tz=timezone.utc)
                max_dt = datetime.fromtimestamp(max(timestamps), tz=timezone.utc)
                stats["date_range"] = f"{min_dt.strftime('%Y-%m-%d')} ~ {max_dt.strftime('%Y-%m-%d')}"
            except Exception:  # noqa: BLE001
                pass
        start = (page - 1) * page_size
        end = start + page_size
        page_convs = filtered[start:end]
        return {
            "person_id": person_id,
            "person_name": person_id,
            "total": total,
            "page": page,
            "page_size": page_size,
            "conversations": page_convs,
            "stats": stats,
        }
    def delete_dataset(self, person_id: str, owner: str = "") -> bool:
        safe_id = _safe_person_id(person_id)
        target_dir = self._owner_dir(owner)
        deleted_any = False
        for pattern in [f"{safe_id}_raw.json", f"{safe_id}_style_report.json"]:
            f = target_dir / pattern
            if f.exists():
                f.unlink()
                deleted_any = True
                logger.info("已删除: %s", f)
        if not owner:
            for f in TRAINING_DATA_DIR.glob(f"{glob.escape(safe_id)}*"):
                f.unlink()
                deleted_any = True
        return deleted_any
    def delete_conversation(self, person_id: str, index: int, owner: str = "") -> bool:
        safe_id = _safe_person_id(person_id)
        raw_path = self._owner_dir(owner) / f"{safe_id}_raw.json"
        if not raw_path.exists():
            return False
        try:
            with open(raw_path, encoding="utf-8") as f:
                convs = json.load(f)
        except Exception:  # noqa: BLE001
            return False
        if not isinstance(convs, list) or index < 0 or index >= len(convs):
            return False
        convs.pop(index)
        with open(raw_path, "w", encoding="utf-8") as f:
            json.dump(convs, f, ensure_ascii=False, indent=2)
        return True
    def batch_delete_conversations(self, person_id: str, indices: list[int],
                                   owner: str = "") -> int:
        safe_id = _safe_person_id(person_id)
        raw_path = self._owner_dir(owner) / f"{safe_id}_raw.json"
        if not raw_path.exists():
            return 0
        try:
            with open(raw_path, encoding="utf-8") as f:
                convs = json.load(f)
        except Exception:  # noqa: BLE001
            return 0
        if not isinstance(convs, list):
            return 0
        sorted_indices = sorted(set(indices), reverse=True)
        deleted = 0
        for idx in sorted_indices:
            if 0 <= idx < len(convs):
                convs.pop(idx)
                deleted += 1
        with open(raw_path, "w", encoding="utf-8") as f:
            json.dump(convs, f, ensure_ascii=False, indent=2)
        return deleted
    def get_stats(self, owner: str = "") -> dict[str, Any]:
        datasets = self.list_datasets(owner)
        total_persons = len(datasets)
        total_messages = sum(d.get("message_count", 0) for d in datasets)
        cloned_persons = [d for d in datasets if d.get("has_lora")]
        return {
            "total_persons": total_persons,
            "total_messages": total_messages,
            "cloned_persons": len(cloned_persons),
            "persons": datasets,
        }
    def _detect_source(self, name: str, owner: str = "") -> str:
        raw_path = self._owner_dir(owner) / f"{name}_raw.json"
        if not raw_path.exists():
            return "unknown"
        try:
            with open(raw_path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list) and data:
                return data[0].get("source", "unknown")  # type: ignore[no-any-return]
        except Exception:  # noqa: BLE001
            pass
        return "unknown"
    def _date_to_ts(self, date_str: str, end_of_day: bool = False) -> int:
        try:
            dt = datetime.strptime(date_str, "%Y-%m-%d")  # noqa: DTZ007
            if end_of_day:
                dt = dt.replace(hour=23, minute=59, second=59)
            return int(dt.timestamp())
        except ValueError:
            return 0
