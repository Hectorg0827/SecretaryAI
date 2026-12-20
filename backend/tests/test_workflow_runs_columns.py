"""Admin workflow queries must use columns the workflow_runs table has."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_admin_workflow_queries_use_started_at_not_missing_created_at():
    ddl = (ROOT / "supabase/migrations/20250325000003_workflows.sql").read_text()
    table = ddl[ddl.index("CREATE TABLE IF NOT EXISTS workflow_runs"):]
    table = table[: table.index(");")]
    assert "started_at" in table and "created_at" not in table
    admin = (ROOT / "backend/app/api/admin.py").read_text()
    blocks = re.findall(r'table\("workflow_runs"\)(.*?)(?:\.execute\(\)|\n\s*\))', admin, re.S)
    assert len(blocks) >= 2
    for block in blocks:
        assert "created_at" not in block
    assert '.order("started_at", desc=True)' in admin


def test_workflow_reaper_uses_started_at_not_missing_updated_at():
    ddl = (ROOT / "supabase/migrations/20250325000003_workflows.sql").read_text()
    table = ddl[ddl.index("CREATE TABLE IF NOT EXISTS workflow_runs"):]
    table = table[: table.index(");")]
    assert "started_at" in table and "updated_at" not in table
    reaper = (ROOT / "backend/tasks/workflow_reaper.py").read_text()
    blocks = re.findall(r'table\("workflow_runs"\)(.*?)(?:\.execute\(\)|\n\s*\))', reaper, re.S)
    assert len(blocks) >= 2
    for block in blocks:
        assert "updated_at" not in block
        assert "created_at" not in block
    assert '.lt("started_at", cutoff)' in reaper
