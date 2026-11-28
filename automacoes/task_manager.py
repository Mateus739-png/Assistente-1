"""Gerenciamento de tarefas de conversa, sem executar ações externas.

O histórico vive apenas na sessão atual. A execução é fornecida pela interface
e cada etapa precisa ser iniciada e concluída explicitamente.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from enum import Enum
import hashlib
import re
import threading
import time
import uuid
from typing import Any, Callable


class TaskStatus(str, Enum):
    RECEIVED = "received"
    INTERPRETED = "interpreted"
    WAITING_INFO = "waiting_info"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class StepStatus(str, Enum):
    PENDING = "pending"
    WAITING_INFO = "waiting_info"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class TaskStep:
    step_id: str
    index: int
    intent: dict[str, Any] = field(default_factory=dict)
    command: str | None = None
    status: StepStatus = StepStatus.PENDING
    dependencies: list[int] = field(default_factory=list)
    attempts: int = 0
    result: Any = None
    error: str | None = None
    awaiting_confirmation: bool = False
    resume_text: str | None = None
    started_at: float | None = None
    finished_at: float | None = None


@dataclass
class Task:
    task_id: str
    original_text: str
    created_at: float
    updated_at: float
    status: TaskStatus = TaskStatus.RECEIVED
    interpretation: dict[str, Any] | None = None
    steps: list[TaskStep] = field(default_factory=list)
    clarification: str | None = None
    result: Any = None
    failure: str | None = None
    corrections: list[dict[str, Any]] = field(default_factory=list)
    references: list[dict[str, Any]] = field(default_factory=list)
    idempotency_key: str = ""


_TERMINAL = {TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED}
_IN_FLIGHT = {
    TaskStatus.RECEIVED,
    TaskStatus.INTERPRETED,
    TaskStatus.WAITING_INFO,
    TaskStatus.RUNNING,
}


class TaskManager:
    """Guarda tarefas da sessão e impede repetição de etapas concluídas."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic, dedupe_seconds: float = 8.0):
        self._clock = clock
        self._dedupe_seconds = dedupe_seconds
        self._tasks: dict[str, Task] = {}
        self._lock = threading.RLock()
        self.execution_lock = threading.RLock()

    @staticmethod
    def _key(text: str) -> str:
        normalized = re.sub(r"\s+", " ", text.casefold()).strip()
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    def create(self, text: str) -> tuple[Task, bool]:
        """Retorna (tarefa, criada); duplicatas em voo não criam uma nova tarefa."""
        now = self._clock()
        key = self._key(text)
        with self._lock:
            for task in reversed(tuple(self._tasks.values())):
                if (
                    task.idempotency_key == key
                    and task.status in _IN_FLIGHT
                    and (task.status == TaskStatus.WAITING_INFO or now - task.updated_at <= self._dedupe_seconds)
                ):
                    return deepcopy(task), False
            task = Task(
                task_id=f"task-{uuid.uuid4().hex}",
                original_text=text,
                created_at=now,
                updated_at=now,
                idempotency_key=key,
            )
            self._tasks[task.task_id] = task
            return deepcopy(task), True

    def interpret(self, task_id: str, interpretation: dict[str, Any], actions: list[dict[str, Any]] | None = None) -> Task:
        with self._lock:
            task = self._require(task_id)
            if task.status != TaskStatus.RECEIVED:
                raise ValueError(f"Cannot interpret task in state {task.status.value}")
            task.interpretation = deepcopy(interpretation)
            task.steps = [
                TaskStep(
                    step_id=f"{task_id}-step-{index + 1}",
                    index=index,
                    intent=deepcopy(action),
                    command=action.get("canonical_command"),
                    dependencies=[index - 1] if index else [],
                    status=StepStatus.WAITING_INFO
                    if action.get("requires_clarification") or not action.get("canonical_command")
                    else StepStatus.PENDING,
                )
                for index, action in enumerate(actions or [])
            ]
            task.status = TaskStatus.INTERPRETED
            task.updated_at = self._clock()
            return deepcopy(task)

    def start_step(self, task_id: str, step_index: int) -> bool:
        """Marca uma etapa como iniciada; retorna False se ela já foi concluída/em execução."""
        with self._lock:
            task = self._require(task_id)
            step = self._step(task, step_index)
            if task.status in _TERMINAL or step.status != StepStatus.PENDING:
                return False
            if any(self._step(task, dep).status != StepStatus.COMPLETED for dep in step.dependencies):
                return False
            step.status = StepStatus.RUNNING
            step.attempts += 1
            step.started_at = self._clock()
            step.finished_at = None
            step.error = None
            task.status = TaskStatus.RUNNING
            task.updated_at = step.started_at
            return True

    def complete_step(self, task_id: str, step_index: int, result: Any = None) -> Task:
        with self._lock:
            task = self._require(task_id)
            step = self._step(task, step_index)
            if step.status != StepStatus.RUNNING:
                raise ValueError("Only a running step can be completed")
            step.status = StepStatus.COMPLETED
            step.result = deepcopy(result)
            step.resume_text = None
            step.finished_at = self._clock()
            task.updated_at = step.finished_at
            if task.steps and all(item.status == StepStatus.COMPLETED for item in task.steps):
                task.status = TaskStatus.COMPLETED
                task.result = [deepcopy(item.result) for item in task.steps]
                task.clarification = None
            else:
                task.status = TaskStatus.RUNNING
            return deepcopy(task)

    def wait_for_info(self, task_id: str, question: str, step_index: int | None = None) -> Task:
        with self._lock:
            task = self._require(task_id)
            if task.status in _TERMINAL:
                raise ValueError("A terminal task cannot wait for new information")
            if step_index is not None:
                step = self._step(task, step_index)
                if step.status == StepStatus.COMPLETED:
                    raise ValueError("A completed step cannot return to clarification")
                step.status = StepStatus.WAITING_INFO
            task.status = TaskStatus.WAITING_INFO
            task.clarification = question
            task.updated_at = self._clock()
            return deepcopy(task)

    def wait_for_confirmation(self, task_id: str, question: str, step_index: int) -> Task:
        with self._lock:
            task = self._require(task_id)
            if task.status in _TERMINAL:
                raise ValueError("A terminal task cannot wait for confirmation")
            step = self._step(task, step_index)
            if step.status == StepStatus.COMPLETED:
                raise ValueError("A completed step cannot wait for confirmation")
            step.status = StepStatus.WAITING_INFO
            step.awaiting_confirmation = True
            task.status = TaskStatus.WAITING_INFO
            task.clarification = question
            task.updated_at = self._clock()
            return deepcopy(task)

    def approve_confirmation(self, task_id: str, answer: str) -> tuple[Task, int]:
        with self._lock:
            task = self._require(task_id)
            step = next((item for item in reversed(task.steps) if item.status == StepStatus.WAITING_INFO and item.awaiting_confirmation), None)
            if step is None or task.status != TaskStatus.WAITING_INFO:
                raise ValueError("Task has no pending confirmation")
            step.status = StepStatus.PENDING
            step.awaiting_confirmation = False
            step.resume_text = answer
            task.corrections.append({"text": answer, "step_index": step.index, "at": self._clock(), "kind": "confirmation"})
            task.clarification = None
            task.status = TaskStatus.INTERPRETED
            task.updated_at = self._clock()
            return deepcopy(task), step.index

    def fulfill_pending(self, task_id: str, follow_up: str, intent: dict[str, Any]) -> tuple[Task, int]:
        """Atualiza somente a etapa aguardando dados; etapas concluídas são preservadas."""
        with self._lock:
            task = self._require(task_id)
            step = next((item for item in reversed(task.steps) if item.status == StepStatus.WAITING_INFO), None)
            if step is None or task.status != TaskStatus.WAITING_INFO:
                raise ValueError("Task has no pending clarification")
            if step.awaiting_confirmation:
                raise ValueError("A confirmation must be answered through the confirmation flow")
            step.intent = deepcopy(intent)
            step.command = intent.get("canonical_command")
            step.status = StepStatus.PENDING
            task.corrections.append({"text": follow_up, "step_index": step.index, "at": self._clock(), "kind": "clarification"})
            previous_interpretation = task.interpretation or {}
            task.interpretation = {
                **previous_interpretation,
                "latest_follow_up": follow_up,
                "resolved_intent": deepcopy(intent),
            }
            task.clarification = None
            task.status = TaskStatus.INTERPRETED
            task.updated_at = self._clock()
            return deepcopy(task), step.index

    def record_correction(self, task_id: str, text: str, intent: dict[str, Any] | None = None, step_index: int | None = None) -> Task:
        with self._lock:
            task = self._require(task_id)
            if step_index is None:
                step_index = next((step.index for step in reversed(task.steps) if step.status != StepStatus.COMPLETED), None)
            if intent is not None and step_index is not None and self._step(task, step_index).status == StepStatus.COMPLETED:
                raise ValueError("Completed work is not automatically repeated or rewritten")
            task.corrections.append({"text": text, "step_index": step_index, "at": self._clock(), "kind": "correction"})
            if intent is not None and step_index is not None:
                step = self._step(task, step_index)
                step.intent = deepcopy(intent)
                step.command = intent.get("canonical_command")
            task.updated_at = self._clock()
            return deepcopy(task)

    def add_reference(self, task_id: str, reference: str, resolved_to: str | None = None) -> Task:
        with self._lock:
            task = self._require(task_id)
            task.references.append({"reference": reference, "resolved_to": resolved_to, "at": self._clock()})
            task.updated_at = self._clock()
            return deepcopy(task)

    def fail_step(self, task_id: str, step_index: int, error: str) -> Task:
        with self._lock:
            task = self._require(task_id)
            step = self._step(task, step_index)
            if step.status != StepStatus.RUNNING:
                raise ValueError("Only a running step can fail")
            step.status = StepStatus.FAILED
            step.error = error
            step.finished_at = self._clock()
            task.status = TaskStatus.FAILED
            task.failure = error
            task.updated_at = step.finished_at
            return deepcopy(task)

    def fail(self, task_id: str, error: str) -> Task:
        with self._lock:
            task = self._require(task_id)
            task.status = TaskStatus.FAILED
            task.failure = error
            task.updated_at = self._clock()
            return deepcopy(task)

    def recover(self, task_id: str) -> list[int]:
        """Reabilita só etapas incompletas; não executa nada automaticamente."""
        with self._lock:
            task = self._require(task_id)
            if task.status != TaskStatus.FAILED:
                raise ValueError("Only failed tasks can be recovered")
            failed = [step for step in task.steps if step.status == StepStatus.FAILED]
            for step in failed:
                step.status = StepStatus.PENDING
                step.error = None
            task.failure = None
            task.status = TaskStatus.INTERPRETED
            task.updated_at = self._clock()
            return [step.index for step in task.steps if step.status != StepStatus.COMPLETED]

    def cancel(self, task_id: str, reason: str = "cancelled by user", step_index: int | None = None) -> Task:
        with self._lock:
            task = self._require(task_id)
            if task.status in _TERMINAL:
                return deepcopy(task)
            if any(step.status == StepStatus.RUNNING for step in task.steps):
                raise ValueError("A running external action cannot be interrupted safely")
            if step_index is not None:
                target = self._step(task, step_index)
                if target.status == StepStatus.COMPLETED:
                    raise ValueError("A completed step cannot be cancelled")
                for step in task.steps:
                    if step.index >= step_index and step.status != StepStatus.COMPLETED:
                        step.status = StepStatus.CANCELLED
                        step.awaiting_confirmation = False
                        step.resume_text = None
            else:
                for step in task.steps:
                    if step.status != StepStatus.COMPLETED:
                        step.status = StepStatus.CANCELLED
                        step.awaiting_confirmation = False
                        step.resume_text = None
            task.status = TaskStatus.CANCELLED
            task.failure = reason
            task.clarification = None
            task.updated_at = self._clock()
            return deepcopy(task)

    def complete_without_actions(self, task_id: str, result: Any = None) -> Task:
        with self._lock:
            task = self._require(task_id)
            if task.status not in {TaskStatus.RECEIVED, TaskStatus.INTERPRETED}:
                raise ValueError("Cannot complete this task from its current state")
            if task.steps:
                raise ValueError("A task with action steps must complete those steps explicitly")
            task.status = TaskStatus.COMPLETED
            task.result = deepcopy(result)
            task.updated_at = self._clock()
            return deepcopy(task)

    def get(self, task_id: str) -> Task | None:
        with self._lock:
            task = self._tasks.get(task_id)
            return deepcopy(task) if task else None

    def history(self) -> list[Task]:
        with self._lock:
            return [deepcopy(task) for task in self._tasks.values()]

    def pending_confirmation(self) -> tuple[Task, TaskStep] | None:
        with self._lock:
            for task in reversed(tuple(self._tasks.values())):
                if task.status != TaskStatus.WAITING_INFO:
                    continue
                step = next((item for item in reversed(task.steps) if item.awaiting_confirmation), None)
                if step:
                    return deepcopy(task), deepcopy(step)
        return None

    def _require(self, task_id: str) -> Task:
        task = self._tasks.get(task_id)
        if task is None:
            raise KeyError(task_id)
        return task

    @staticmethod
    def _step(task: Task, index: int) -> TaskStep:
        if index < 0 or index >= len(task.steps):
            raise IndexError(index)
        return task.steps[index]
