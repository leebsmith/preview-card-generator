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
from ograph.adapters.gcs.locking import (
    NAMESPACE_LOCK_TTL_SECONDS,
    NamespaceLockBusyError,
    NamespaceLockHandle,
    acquire_namespace_lock,
    namespace_lock,
    release_namespace_lock,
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
    "NamespaceLockBusyError",
    "NamespaceLockHandle",
    "NAMESPACE_LOCK_TTL_SECONDS",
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
    "acquire_namespace_lock",
    "execute_account_deletion_plan",
    "namespace_lock",
    "release_namespace_lock",
    "execute_cleanup_plan",
    "execute_publish_plan",
]
