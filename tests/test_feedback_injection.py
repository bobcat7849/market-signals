"""TD-002(c): die gerenderten Templates tragen genau eine feedback.js-Zeile.

Ohne die Zeile verlieren index.html und methodik.html bei jedem Monatslauf ihre
Einstiegspunkte (FR-001); unquotierte Jinja-Marker würden das Rendern brechen
oder das Attribut leer ausliefern. Der Test treibt die Pipeline mit der
synthetischen Fixture und prüft nur die Injektionszeile, keine Dateninhalte.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path


def test_site_traegt_die_feedback_injektionszeile(
    snapshot_dir: Path, run_cli: Callable[..., tuple[int, Path]]
) -> None:
    code, out = run_cli(snapshot_dir)
    assert code == 0
    for name, label in (
        ("index.html", "Marktsignale"),
        ("methodik.html", "Marktsignale — Methodik"),
    ):
        html = (out / name).read_text(encoding="utf-8")
        line = f'<script src="/feedback.js" data-bob-page="{label}" defer></script>'
        assert html.count(line) == 1, name
        assert html.count("feedback.js") == 1, name
        assert re.search(re.escape(line) + r"\s*</body>", html), name
