"""Histórico persistente de conversas, separado da memória permanente."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import uuid
from typing import Any, Iterable


DEFAULT_CONVERSATIONS_DIR = Path(__file__).resolve().parents[1] / "memoria" / "conversas"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f"{path.stem}-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            json.dump(data, output, ensure_ascii=False, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as source:
        return json.load(source)


@dataclass(frozen=True)
class Message:
    message_id: str
    author: str
    content: str
    created_at: str
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def create(cls, author: str, content: str, *, metadata: dict[str, Any] | None = None) -> "Message":
        return cls(str(uuid.uuid4()), author, content, _now(), dict(metadata or {}))

    def to_dict(self) -> dict[str, Any]:
        return {
            "message_id": self.message_id,
            "author": self.author,
            "content": self.content,
            "created_at": self.created_at,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Message":
        if not isinstance(data, dict) or not data.get("message_id") or not data.get("author"):
            raise ValueError("Mensagem inválida")
        return cls(
            message_id=str(data["message_id"]),
            author=str(data["author"]),
            content=str(data.get("content", "")),
            created_at=str(data.get("created_at") or _now()),
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass
class Conversation:
    conversation_id: str
    title: str
    created_at: str
    updated_at: str
    messages: list[Message] = field(default_factory=list)
    deleted_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": 1,
            "conversation_id": self.conversation_id,
            "title": self.title,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "deleted_at": self.deleted_at,
            "messages": [message.to_dict() for message in self.messages],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Conversation":
        messages = []
        seen = set()
        for raw in data.get("messages", []):
            message = Message.from_dict(raw)
            if message.message_id not in seen:
                messages.append(message)
                seen.add(message.message_id)
        return cls(
            conversation_id=str(data["conversation_id"]),
            title=str(data.get("title") or "Nova conversa"),
            created_at=str(data.get("created_at") or _now()),
            updated_at=str(data.get("updated_at") or data.get("created_at") or _now()),
            messages=messages,
            deleted_at=data.get("deleted_at"),
        )


class ConversationStore:
    """Armazena cada conversa em arquivo próprio e mantém um índice leve."""

    def __init__(self, directory: str | os.PathLike[str] = DEFAULT_CONVERSATIONS_DIR):
        self.directory = Path(directory)
        self.index_path = self.directory / "index.json"
        self.backup_dir = self.directory / "backups"
        self._lock = threading.RLock()

    def create(self, title: str | None = None) -> Conversation:
        with self._lock:
            now = _now()
            conversation = Conversation(
                conversation_id=str(uuid.uuid4()),
                title=(title or "Nova conversa").strip() or "Nova conversa",
                created_at=now,
                updated_at=now,
            )
            self._save_conversation(conversation)
            index = self._load_index()
            index[conversation.conversation_id] = self._metadata(conversation)
            self._save_index(index)
            return conversation

    def append_message(self, conversation_id: str, author: str, content: str, *, metadata=None, message_id=None) -> Message:
        with self._lock:
            conversation = self.load(conversation_id, include_deleted=True)
            message = Message(message_id or str(uuid.uuid4()), author, str(content), _now(), dict(metadata or {}))
            if any(item.message_id == message.message_id for item in conversation.messages):
                return next(item for item in conversation.messages if item.message_id == message.message_id)
            conversation.messages.append(message)
            conversation.updated_at = message.created_at
            if conversation.title == "Nova conversa" and author.casefold() in {"você", "voce", "user", "usuário", "usuario"}:
                conversation.title = self._title_from(content)
            self._save_conversation(conversation)
            index = self._load_index()
            index[conversation.conversation_id] = self._metadata(conversation)
            self._save_index(index)
            return message

    def load(self, conversation_id: str, *, include_deleted: bool = False) -> Conversation:
        with self._lock:
            conversation = Conversation.from_dict(_read_json(self._conversation_path(conversation_id)))
            if conversation.deleted_at and not include_deleted:
                raise FileNotFoundError(conversation_id)
            return conversation

    def list(self, *, include_deleted: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            values = list(self._load_index().values())
            if not include_deleted:
                values = [item for item in values if not item.get("deleted_at")]
            return sorted(values, key=lambda item: item.get("updated_at", ""), reverse=True)

    def rename(self, conversation_id: str, title: str) -> Conversation:
        with self._lock:
            conversation = self.load(conversation_id, include_deleted=True)
            conversation.title = title.strip() or "Nova conversa"
            conversation.updated_at = _now()
            self._save_conversation(conversation)
            index = self._load_index()
            index[conversation_id] = self._metadata(conversation)
            self._save_index(index)
            return conversation

    def delete(self, conversation_id: str) -> Conversation:
        with self._lock:
            conversation = self.load(conversation_id, include_deleted=True)
            conversation.deleted_at = _now()
            conversation.updated_at = conversation.deleted_at
            self._save_conversation(conversation)
            index = self._load_index()
            index[conversation_id] = self._metadata(conversation)
            self._save_index(index)
            return conversation

    def recover(self, conversation_id: str) -> Conversation:
        with self._lock:
            conversation = self.load(conversation_id, include_deleted=True)
            conversation.deleted_at = None
            conversation.updated_at = _now()
            self._save_conversation(conversation)
            index = self._load_index()
            index[conversation_id] = self._metadata(conversation)
            self._save_index(index)
            return conversation

    def select_context(self, conversation_id: str, *, max_chars: int = 12000, max_messages: int = 30) -> list[dict[str, str]]:
        """Seleciona mensagens sem exceder o orçamento do modelo."""
        conversation = self.load(conversation_id)
        if not conversation.messages:
            return []
        selected: list[Message] = []
        first_user = next((message for message in conversation.messages if message.author.casefold() in {"você", "voce", "user"}), None)
        if first_user:
            selected.append(first_user)
        for message in reversed(conversation.messages):
            if message in selected:
                continue
            if len(selected) >= max_messages:
                break
            selected.append(message)
        selected_ids = {message.message_id for message in selected}
        selected = [message for message in conversation.messages if message.message_id in selected_ids]
        total = 0
        result = []
        for message in selected:
            size = len(message.content)
            if result and total + size > max_chars:
                continue
            result.append({"role": "user" if message.author.casefold() in {"você", "voce", "user"} else "assistant", "content": message.content})
            total += size
        return result

    def _conversation_path(self, conversation_id: str) -> Path:
        if not re.fullmatch(r"[0-9a-fA-F-]{36}", conversation_id):
            raise ValueError("ID de conversa inválido")
        return self.directory / f"{conversation_id}.json"

    def _load_index(self) -> dict[str, Any]:
        if not self.index_path.exists():
            return {}
        try:
            data = _read_json(self.index_path)
            return dict(data.get("conversations", {})) if isinstance(data, dict) else {}
        except (OSError, ValueError, json.JSONDecodeError):
            backup = self.backup_dir / "index.json.bak"
            if backup.exists():
                return dict(_read_json(backup).get("conversations", {}))
            raise

    def _save_index(self, conversations: dict[str, Any]) -> None:
        if self.index_path.exists():
            self._backup(self.index_path)
        _atomic_write(self.index_path, {"version": 1, "conversations": conversations})

    def _save_conversation(self, conversation: Conversation) -> None:
        path = self._conversation_path(conversation.conversation_id)
        if path.exists():
            self._backup(path)
        _atomic_write(path, conversation.to_dict())

    def _backup(self, path: Path) -> None:
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, self.backup_dir / f"{path.name}.bak")

    @staticmethod
    def _metadata(conversation: Conversation) -> dict[str, Any]:
        return {
            "conversation_id": conversation.conversation_id,
            "title": conversation.title,
            "created_at": conversation.created_at,
            "updated_at": conversation.updated_at,
            "message_count": len(conversation.messages),
            "deleted_at": conversation.deleted_at,
        }

    @staticmethod
    def _title_from(content: str) -> str:
        title = re.sub(r"\s+", " ", content.strip())
        return title[:57] + "..." if len(title) > 60 else title or "Nova conversa"


