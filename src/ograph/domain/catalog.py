"""Pure public card-catalog rules derived from object key listings."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from ograph.domain.cards import CardValidationError, validate_slug, validate_user
from ograph.domain.reconciliation import reconcile_namespace


@dataclass(frozen=True)
class CatalogNamespace:
    """One discoverable namespace and its complete, valid card slugs.

    Attributes:
        namespace: Validated public namespace slug.
        cards: Sorted complete-bundle card slugs (HTML + paired PDF).
    """

    namespace: str
    cards: tuple[str, ...]


def build_public_catalog(keys: Iterable[str]) -> tuple[CatalogNamespace, ...]:
    """Build a sorted public catalog from bucket object keys.

    Includes only namespaces with at least one complete bundle: a direct-child
    ``<namespace>/cards/<slug>.html`` object paired with
    ``<namespace>/content/<slug>.pdf`` and a valid namespace/card slug. Excludes
    incomplete cards, dangling PDFs, ``_staging/``, ``_namespace.json``, folder
    markers, nested keys, art objects, and legacy non-conforming stems.

    Args:
        keys: Object keys from a whole-bucket storage listing.

    Returns:
        Sorted tuple of ``CatalogNamespace`` entries; namespaces with no
        complete valid cards are omitted.
    """
    by_namespace: dict[str, list[str]] = {}
    for key in keys:
        if not isinstance(key, str) or "/" not in key:
            continue
        namespace = key.split("/", 1)[0]
        by_namespace.setdefault(namespace, []).append(key)

    catalog: list[CatalogNamespace] = []
    for namespace in sorted(by_namespace):
        try:
            user = validate_user(namespace)
        except CardValidationError:
            continue
        namespace_keys = by_namespace[namespace]
        reconciliation = reconcile_namespace(
            user,
            card_keys=namespace_keys,
            content_keys=namespace_keys,
            content_generations={},
        )
        cards: list[str] = []
        for entry in reconciliation.cards:
            if entry.status != "Live":
                continue
            try:
                cards.append(validate_slug(entry.card_slug))
            except CardValidationError:
                continue
        if cards:
            catalog.append(CatalogNamespace(namespace=user, cards=tuple(sorted(cards))))
    return tuple(catalog)
