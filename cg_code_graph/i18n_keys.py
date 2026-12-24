"""Localization and resource-key indexer pass (#312).

The graph nodes stay `i18n:<key>` with `USES_I18N` edges. This module is the
stable import path for that pass; extraction lives in `l10n`.
"""
from .l10n import apply, catalog_kind, catalog_rels, catalogs_present, defined_keys

__all__ = ["apply", "catalog_kind", "catalog_rels", "catalogs_present", "defined_keys"]
