"""Assemble a self-contained folder that Vercel can deploy (Groundwork with live search).

Run from web_app:   python tools/build_vercel_bundle.py [output folder]
Default output:     %USERPROFILE%/groundwork-vercel   (outside OneDrive; ~200 MB of data is copied)
Then deploy with:   cd <output folder>  and  npx vercel deploy --prod

The folder keeps the project layout (Workflow file/web_app, app_v2, osemn_outputs_v2), so the app's own path
settings work unchanged. It never contains web_app/.env, app_v2/.streamlit/secrets.toml or any audit log:
set OPENAI_API_KEY in the Vercel project's environment variables instead. A .vercel folder (the link to the
Vercel project) is kept between rebuilds.
"""
import shutil
import sys
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent
WF = WEB.parent
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home() / "groundwork-vercel"
SKIP = shutil.ignore_patterns("__pycache__", "*.pyc", ".env", "secrets.toml", "*.db-journal")

ENTRY = '''"""Vercel entry point: the Groundwork FastAPI app from Workflow file/web_app."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "Workflow file" / "web_app"))

from backend.main import app  # noqa: E402,F401
'''

REQUIREMENTS = """fastapi>=0.115
pandas>=3.0.1
numpy>=2.4.2
joblib>=1.5.3
catboost>=1.2.10
openpyxl>=3.1
reportlab>=4.0
pillow>=10
"""

VERCEL_JSON = """{
  "functions": {
    "app.py": {
      "maxDuration": 300
    }
  }
}
"""


def copy_tree(src, dst):
    shutil.copytree(src, dst, ignore=SKIP)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for child in OUT.iterdir():                       # fresh copy, but keep the link to the Vercel project
        if child.name != ".vercel":
            shutil.rmtree(child) if child.is_dir() else child.unlink()

    wf = OUT / "Workflow file"
    copy_tree(WEB / "backend", wf / "web_app" / "backend")
    copy_tree(WEB / "frontend", wf / "web_app" / "frontend")
    (wf / "app_v2").mkdir(parents=True)
    for name in ("services.py", "recsys_core.py", "README.md"):
        shutil.copy2(WF / "app_v2" / name, wf / "app_v2" / name)
    (wf / "labelling_app").mkdir()
    shutil.copy2(WF / "labelling_app" / "README.md", wf / "labelling_app" / "README.md")
    shutil.copy2(WF / "House_Price_OSEMN_Workflow_v2.ipynb", wf / "House_Price_OSEMN_Workflow_v2.ipynb")

    out_src, out_dst = WF / "osemn_outputs_v2", wf / "osemn_outputs_v2"
    out_dst.mkdir()
    shutil.copy2(out_src / "results_manifest.json", out_dst / "results_manifest.json")
    copy_tree(out_src / "tables", out_dst / "tables")
    copy_tree(out_src / "figures", out_dst / "figures")
    (out_dst / "prototype").mkdir()
    for name in ("bundle.json", "price_model.joblib", "inventory_matrix.npz", "property.db", "latency_measurement.json"):
        shutil.copy2(out_src / "prototype" / name, out_dst / "prototype" / name)

    (OUT / "app.py").write_text(ENTRY, encoding="utf-8")
    (OUT / "requirements.txt").write_text(REQUIREMENTS, encoding="utf-8")
    (OUT / ".python-version").write_text("3.14\n", encoding="utf-8")
    (OUT / "vercel.json").write_text(VERCEL_JSON, encoding="utf-8")
    # `vercel link` writes .env.local (a short-lived token); never upload it or any other .env file
    (OUT / ".vercelignore").write_text(".env\n.env.*\n.vercel\n__pycache__\n", encoding="utf-8")

    leaked = [p for p in OUT.rglob("*") if p.name in (".env", "secrets.toml") or p.suffix == ".db" and p.name != "property.db"]
    if leaked:
        raise SystemExit(f"refusing: secret or log files in the bundle: {leaked}")
    size = sum(p.stat().st_size for p in OUT.rglob("*") if p.is_file() and ".vercel" not in p.parts) / 1e6
    print(f"bundle ready: {OUT}  ({size:,.0f} MB)")


if __name__ == "__main__":
    main()
