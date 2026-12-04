"""Add a field run to the website from the zip made by evaluate_real_results.ipynb (last cell).

    python scripts/import_figures.py EikoDD_AKReal_BB_v1_akan_s9_TOMO_figures.zip
    python scripts/import_figures.py path/to/figures_folder --id EikoDD_AKReal_BB_v1_akan_s9

What it does:
  - puts every figure in results/field/runs/<run id>/, flattened, as .webp (smaller than PNG):
      depth_slices/*_<z>km.png         -> depth slider (dlnV, and Vp if there are inverted_vp_* files)
      lon_sections/*_lat<lat>N.png     -> east-west section slider
      lon_sections_depthavg/*.png      -> depth-average three-panel sections, on the same slider
      everything else                  -> "Other figures", renamed with a letter prefix so they appear in a sensible order
  - skips GIFs (the sliders replace them)
  - writes run.yml from run_metadata.yml if the run has no run.yml yet (marked "confirm: true" until checked);
    an existing run.yml is left alone
  - replaces the run's old images, so re-importing a run updates it

The run id is --id, or the zip's top folder name without "_TOMO".
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

import yaml
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
RUNS = ROOT / "results" / "field" / "runs"
IMG_EXT = {".png", ".jpg", ".jpeg", ".webp"}
MAX_WIDTH = 2600  # px; larger figures are scaled down (the site shows them at most ~1100 px wide)

# Order of the "Other figures" (first match wins): (pattern on the lower-case file stem, new stem)
OTHER_ORDER = [
    (r"slab_profile_depthavg", "a_slab_profile_depthavg"),
    (r"profile_se[_-]nw_vp", "b_profile_se-nw_vp"),
    (r"profile_se[_-]nw", "b_profile_se-nw"),
    (r"profile_sw[_-]ne_vp", "c_profile_sw-ne_vp"),
    (r"profile_sw[_-]ne", "c_profile_sw-ne"),
    (r"ray_coverage", "e_ray_coverage"),
    (r"residuals", "f_residuals"),
    (r"bfgs_convergence|convergence", "g_bfgs_convergence"),
    (r"ell_fit", "h_ell_fit"),
]


def target_name(rel: Path) -> str:
    """New file stem for a figure at rel (path inside the figures folder)."""
    stem = rel.stem
    top = rel.parts[0] if len(rel.parts) > 1 else ""
    if top in ("depth_slices", "lon_sections", "lon_sections_depthavg") or re.search(r"\d+\s*km$|lat\d", stem, re.I):
        return stem
    low = stem.lower()
    for pat, new in OTHER_ORDER:
        if re.fullmatch(pat, low) or re.fullmatch(pat, low.replace("–", "_")):
            return new
    return "z_" + re.sub(r"[^a-z0-9.\-]+", "_", low).strip("_")


def convert(src: Path, dst: Path) -> None:
    im = Image.open(src)
    if im.mode not in ("RGB", "RGBA"):
        im = im.convert("RGBA")
    if im.width > MAX_WIDTH:
        im = im.resize((MAX_WIDTH, round(im.height * MAX_WIDTH / im.width)), Image.LANCZOS)
    im.save(dst, "WEBP", quality=85, method=6)


def run_yml_from_metadata(meta: dict, run_id: str) -> dict:
    g = lambda *keys: _get(meta, *keys)
    sel = g("events", "selection") or {}
    use_das, use_bb = sel.get("use_das"), sel.get("use_bb")
    data = {(True, True): "DAS + BB", (True, False): "DAS only", (False, True): "BB only"}.get((use_das, use_bb))
    sigma, dx = g("inversion", "sigma_smoo"), (g("grid", "dx_dy_dz_km") or [None])[0]
    obj = g("results", "objective_reduction")
    created = str(g("run", "evaluated") or g("run", "created") or "")[:10]
    y = {
        "title": run_id.replace("_", " "),
        "date": created or None,
        "data": data,
        "events": f"{g('events', 'n_events')} events" if g("events", "n_events") else None,
        "phases": "P only (-par 2: Vp only)" if str(g("inversion", "par")) == "2" else None,
        "start": g("starting_model", "source"),
        "smoothing_km": f"≈{2.355 * float(sigma) * float(dx):.0f}" if sigma and dx else None,
        "iterations": g("results", "iterations_completed") or g("inversion", "iterations"),
        "rms": (f"{g('results', 'rms_initial_s')} s → {g('results', 'rms_final_s')} s"
                + (f"; objective {obj}" if obj else "")) if g("results", "rms_final_s") else None,
        "source": f"AlaskaTomography, real_data_inversion (run {run_id})",
        "status": "done",
        "confirm": True,
        "notes": (g("notes") or "").strip() or None,
    }
    return {k: v for k, v in y.items() if v not in (None, "")}


def _get(d, *keys):
    for k in keys:
        if not isinstance(d, dict) or k not in d:
            return None
        d = d[k]
    return d


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", help="zip from evaluate_real_results.ipynb, or a figures folder")
    ap.add_argument("--id", help="run id (folder name on the site); default: the zip's top folder without _TOMO")
    a = ap.parse_args(argv)

    src = Path(a.source)
    tmp = None
    if src.is_file():
        tmp = Path(tempfile.mkdtemp())
        with zipfile.ZipFile(src) as z:
            for m in z.namelist():  # refuse absolute paths and ".." in the archive
                if m.startswith("/") or ".." in Path(m).parts:
                    sys.exit(f"Unsafe path in zip: {m}")
            z.extractall(tmp)
        tops = [p for p in tmp.iterdir() if not p.name.startswith("__MACOSX")]
        base = tops[0] if len(tops) == 1 and tops[0].is_dir() else tmp
        default_id = base.name if base is not tmp else src.stem.replace("_figures", "")
    else:
        base = src
        default_id = src.parent.name if src.name == "figures" else src.name
    run_id = a.id or re.sub(r"_TOMO$", "", default_id)

    dest = RUNS / run_id
    dest.mkdir(parents=True, exist_ok=True)
    for old in dest.iterdir():
        if old.suffix.lower() in IMG_EXT | {".gif"}:
            old.unlink()

    counts = {"depth": 0, "sections": 0, "depthavg": 0, "other": 0}
    seen = {}
    for f in sorted(base.rglob("*")):
        if f.suffix.lower() not in IMG_EXT:
            continue
        rel = f.relative_to(base)
        new = target_name(rel)
        if new in seen:
            print(f"  skipped {rel}: same name as {seen[new]}")
            continue
        seen[new] = rel
        convert(f, dest / f"{new}.webp")
        kind = ("depthavg" if "depthavg" in new and "lat" in new else "sections" if re.search(r"lat\d", new)
                else "depth" if re.search(r"\d+km$", new) else "other")
        counts[kind] += 1

    meta_file = next(base.rglob("run_metadata.yml"), None)
    run_yml = dest / "run.yml"
    if run_yml.exists():
        print(f"Kept the existing {run_yml.relative_to(ROOT)}")
    elif meta_file:
        y = run_yml_from_metadata(yaml.safe_load(meta_file.read_text()) or {}, run_id)
        run_yml.write_text(yaml.safe_dump(y, sort_keys=False, allow_unicode=True, width=120))
        print(f"Wrote {run_yml.relative_to(ROOT)} from run_metadata.yml (confirm: true until checked)")
    else:
        run_yml.write_text(yaml.safe_dump({"title": run_id.replace("_", " "), "status": "done", "confirm": True}, sort_keys=False))
        print(f"No run_metadata.yml in the upload: wrote a minimal {run_yml.relative_to(ROOT)}")
    if tmp:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"{run_id}: {counts['depth']} depth slices, {counts['sections']} east-west sections, "
          f"{counts['depthavg']} depth-average sections, {counts['other']} other figures -> {dest.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
