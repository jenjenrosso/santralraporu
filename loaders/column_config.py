"""
SCADA Column Configuration & Resolver Facade
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu
"""

from loaders.column_resolver import (
    ScadaSchema,
    resolve_scada_schema,
    resolve_scada_schema as resolve_scada_columns
)

__all__ = ["ScadaSchema", "resolve_scada_schema", "resolve_scada_columns"]
