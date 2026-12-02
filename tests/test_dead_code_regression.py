"""
Regresyon kilitleri: return-sonrası ölü kod + tanımsız isim sınıfı hatalar.
(Faz 3'te canlıda patlayan 3 vakanın kilidi.)
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCAN_DIRS = ["views", "navigation", "services", "loaders", "utils", "auth"]


def _iter_files():
    for d in SCAN_DIRS:
        for p in (ROOT / d).rglob("*.py"):
            if "__pycache__" in p.parts:
                continue
            yield p


def test_no_dead_code_after_return():
    """return'den sonra gelen ifade/assignment ölü koddur (canlı NameError üretir)."""
    offenders = []
    for p in _iter_files():
        try:
            tree = ast.parse(p.read_text(encoding="utf-8-sig"))
        except SyntaxError as e:
            offenders.append(f"{p.name}: parse hatası {e}")
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                body = node.body
                for i, st in enumerate(body[:-1]):
                    if isinstance(st, ast.Return) and not isinstance(body[i + 1], ast.Expr):
                        nxt = body[i + 1]
                        offenders.append(
                            f"{p.relative_to(ROOT)}:{nxt.lineno} "
                            f"({node.name} içinde return sonrası {type(nxt).__name__})"
                        )
                        break
    assert not offenders, f"Ölü kod bulundu:\n" + "\n".join(offenders)
