"""Storage adapter package: protocol, in-memory fake, executors, and GCS client."""

from __future__ import annotations

from ograph.adapters.gcs.client import GoogleCloudStorage
from ograph.adapters.gcs.execution import (
    CleanupExecutionError,
    CleanupOutcome,
    PublishConflictError,
    PublishExecutionError,
    PublishOutcome,
    execute_account_deletion_plan,
    execute_cleanup_plan,
    execute_publish_plan,
)
from ograph.adapters.gcs.memory import (
    AddObjectHook,
    FailureRule,
    InMemoryObjectStorage,
    ObjectHook,
    RemoveObjectHook,
)
from ograph.adapters.gcs.protocol import (
    FailureTiming,
    InjectedStorageFailure,
    ObjectInfo,
    ObjectStorage,
    OperationName,
    PurgeFn,
    StorageError,
    StorageNotFound,
    StoragePreconditionFailed,
)

__all__ = [
    "AddObjectHook",
    "CleanupExecutionError",
    "CleanupOutcome",
    "FailureRule",
    "FailureTiming",
    "GoogleCloudStorage",
    "InMemoryObjectStorage",
    "InjectedStorageFailure",
    "ObjectHook",
    "ObjectInfo",
    "ObjectStorage",
    "OperationName",
    "PublishConflictError",
    "PublishExecutionError",
    "PublishOutcome",
    "PurgeFn",
    "RemoveObjectHook",
    "StorageError",
    "StorageNotFound",
    "StoragePreconditionFailed",
    "execute_account_deletion_plan",
    "execute_cleanup_plan",
    "execute_publish_plan",
]
