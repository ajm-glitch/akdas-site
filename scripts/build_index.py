"""Scan run and model folders and write the JSON indexes the site's viewer reads.

Runs before every render (see `pre-render` in _quarto.yml). You never need to
run it by hand, but `python scripts/build_index.py` works for a quick check.

A folder becomes an entry when it holds a `run.yml` (checkerboard runs, in
results/runs/) or a `model.yml` (starting models, in models/). Images in the
folder are sorted automatically by file name:

  - a number followed by "km" (z020km.png, slice_20km.png, ..._20 km.png)
      -> recovered depth slice at that depth
  - a name starting with "true" plus a depth (true_z020km.png)
      -> true pattern at that depth
  - a name starting with "true" and no depth (true_checkerboard.png)
      -> true pattern used at every depth
  - a depth image with "vp" as a separate word (vp_z020km.png, inverted_vp_20km.png)
      -> absolute-velocity slice at that depth (the viewer adds a toggle)
  - "lat" + a latitude + "N" (inverted_model_lat60.25N.png, inverted_vp_lat60.25N.png)
      -> east-west longitude-depth section at that latitude (second slider; "vp" as above)
      ("depthavg" in the name -> the three-panel depth-average version, shown under it on the same slider)
  - anything else (profiles, residuals, GIFs)
      -> "Other figures", captioned from the file name, with a standard description
         when the name matches one in DESCRIPTIONS
"""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"}
DEPTH_RE = re.compile(r"(\d+(?:\.\d+)?)\s*km", re.IGNORECASE)
VP_RE = re.compile(r"(^|[_\-\s])vp([_\-\s]|$)", re.IGNORECASE)
LAT_RE = re.compile(r"lat(\d+(?:\.\d+)?)\s*N", re.IGNORECASE)
DAVG_RE = re.compile(r"depthavg", re.IGNORECASE)

# Standard description of each kind of "Other figure", matched on the file name (first match wins).
# A run.yml `descriptions:` entry for a file name replaces these.
DESCRIPTIONS = [
    (r"slab_profile_depthavg",
     "One vertical profile cut straight down the dip of the slab (perpendicular to it), through the middle of the earthquakes, "
     "at true scale so the dip angle is real. Left: starting model (AKAN2020); middle: our model; both as % difference from the "
     "starting model's average velocity at each depth, so the slab shows as a fast (blue) band. Right: what the inversion changed "
     "(ours − start). Features that appear in the middle panel but not the left one come from our data."),
    (r"profile.*(^|[_\-\s])vp([_\-\s.]|$)",
     "The same profile in absolute P-wave velocity (km/s). Velocity increases with depth everywhere, so lateral features such "
     "as the slab are subtle here; use it to read off actual velocities."),
    (r"profile",
     "Vertical profile along a fixed line, the same line as in the checkerboard tests so the result can be compared with the "
     "resolution tests. Colours are the % change from the starting model; earthquakes and stations within 10 km of the line are "
     "projected onto it; the green dashed line is the Slab2 slab top."),
    (r"ray_coverage",
     "Number of straight rays (earthquake to receiver) crossing each 5 km block, at several depths. It shows where the data can "
     "constrain the model at all; the white line is the threshold used for the resolved-area outline on the other plots."),
    (r"residual",
     "Travel-time residuals (observed − predicted) before and after the inversion. A better fit gives a narrower histogram "
     "centred on 0."),
    (r"convergence|bfgs",
     "How the misfit dropped with each iteration of the inversion. A curve that flattens out means the run had settled."),
    (r"ell_fit",
     "Fit of the spatial correlation length of the DAS pick errors along the cable, used to weight the DAS picks."),
    (r"\.gif$",
     "Animation of the slices or sections, one frame per depth or latitude."),
]


# Standard captions for known file names (a run.yml `captions:` entry still wins).
CAPTIONS = [
    (r"slab_profile_depthavg", "Down-dip slab profile: initial / ours / change"),
    (r"profile_se-nw.*(^|[_\-\s])vp([_\-\s.]|$)", "SE–NW profile, absolute Vp"),
    (r"profile_se-nw", "SE–NW profile, % change (dlnV)"),
    (r"profile_sw-ne.*(^|[_\-\s])vp([_\-\s.]|$)", "SW–NE profile, absolute Vp"),
    (r"profile_sw-ne", "SW–NE profile, % change (dlnV)"),
    (r"ray_coverage", "Straight-ray coverage"),
    (r"residual", "Travel-time residuals, initial vs final"),
    (r"convergence|bfgs", "Convergence"),
    (r"ell_fit", "DAS pick-error correlation fit"),
]


def standard_caption(name: str) -> str | None:
    for pat, text in CAPTIONS:
        if re.search(pat, name, re.IGNORECASE):
            return text
    return None


def describe(name: str) -> str | None:
    for pat, text in DESCRIPTIONS:
        if re.search(pat, name, re.IGNORECASE):
            return text
    return None


def depth_of(name: str) -> float | None:
    hits = DEPTH_RE.findall(name)
    return float(hits[-1]) if hits else None


def caption_of(name: str) -> str:
    stem = Path(name).stem
    stem = re.sub(r"^(\d+|[a-z])[_-]", "", stem)  # "01_profile" / "a_profile" -> "profile" (prefixes only set the order)
    return re.sub(r"[_-]+", " ", stem).strip().capitalize()


def num(d: float) -> int | float:
    return int(d) if d == int(d) else d


def scan(folder: Path, meta_name: str, url_prefix: str) -> dict | None:
    meta_file = folder / meta_name
    if not meta_file.exists():
        return None
    meta = yaml.safe_load(meta_file.read_text()) or {}

    slices: dict = {}
    slices_vp: dict = {}
    true_slices: dict = {}
    true_any = None
    sections: dict = {}
    sections_vp: dict = {}
    sections_davg: dict = {}
    other = []
    for img in sorted(folder.iterdir()):
        if img.suffix.lower() not in IMAGE_EXT:
            continue
        url = f"{url_prefix}/{folder.name}/{img.name}"
        lower = img.name.lower()
        d = depth_of(img.name)
        lat = LAT_RE.search(Path(img.name).stem)
        if lat and img.suffix.lower() != ".gif":
            stem = Path(img.name).stem
            target = sections_davg if DAVG_RE.search(stem) else sections_vp if VP_RE.search(stem) else sections
            target[f"{float(lat.group(1)):.2f}"] = url
        elif lower.startswith("true"):
            if d is None:
                true_any = url
            else:
                true_slices[num(d)] = url
        elif d is not None and img.suffix.lower() != ".gif":
            (slices_vp if VP_RE.search(Path(img.name).stem) else slices)[num(d)] = url
        else:
            other.append({"src": url, "caption": standard_caption(img.name) or caption_of(img.name), "description": describe(img.name)})

    # Optional per-depth metrics: metrics.csv with a depth_km column plus any
    # number of metric columns (ssim, corr, ...).
    metrics = None
    mfile = folder / "metrics.csv"
    if mfile.exists():
        with mfile.open() as fh:
            rows = list(csv.DictReader(fh))
        if rows and "depth_km" in rows[0]:
            cols = [c for c in rows[0] if c != "depth_km"]
            metrics = {
                c: {num(float(r["depth_km"])): float(r[c]) for r in rows if r.get(c) not in (None, "")}
                for c in cols
            }

    for key in ("date",):
        if key in meta and not isinstance(meta[key], str):
            meta[key] = str(meta[key])

    captions = meta.pop("captions", {}) or {}
    descriptions = meta.pop("descriptions", {}) or {}
    for o in other:
        fname = o["src"].rsplit("/", 1)[-1]
        if fname in captions:
            o["caption"] = captions[fname]
        if fname in descriptions:
            o["description"] = descriptions[fname]

    return {
        "id": folder.name,
        **meta,
        "depths": sorted(set(slices) | set(slices_vp) | set(true_slices)),
        "slices": {str(k): v for k, v in sorted(slices.items())},
        "slices_vp": {str(k): v for k, v in sorted(slices_vp.items())} or None,
        "true": {str(k): v for k, v in sorted(true_slices.items())},
        "lats": sorted(set(sections) | set(sections_vp) | set(sections_davg), key=float),
        "sections": dict(sorted(sections.items(), key=lambda kv: float(kv[0]))),
        "sections_vp": dict(sorted(sections_vp.items(), key=lambda kv: float(kv[0]))) or None,
        "sections_davg": dict(sorted(sections_davg.items(), key=lambda kv: float(kv[0]))) or None,
        "true_any": true_any,
        "other": other,
        "metrics": {c: {str(k): v for k, v in sorted(m.items())} for c, m in metrics.items()} if metrics else None,
    }


def build(section: str, meta_name: str) -> list[dict]:
    base = ROOT / section
    entries = []
    if base.exists():
        for folder in sorted(p for p in base.iterdir() if p.is_dir()):
            e = scan(folder, meta_name, folder.parent.name)
            if e:
                entries.append(e)
    # Newest first; undated entries last, in folder-name order.
    entries.sort(key=lambda e: e["id"])
    entries.sort(key=lambda e: e.get("date") or "", reverse=True)
    return entries


def main() -> None:
    runs = build("results/runs", "run.yml")
    (ROOT / "results" / "runs.json").write_text(json.dumps(runs, indent=1))
    field = build("results/field/runs", "run.yml")
    (ROOT / "results" / "field" / "runs.json").write_text(json.dumps(field, indent=1))
    models = build("models/items", "model.yml")
    (ROOT / "models" / "models.json").write_text(json.dumps(models, indent=1))
    print(f"build_index: {len(runs)} checkerboard runs, {len(field)} field runs, {len(models)} models")


if __name__ == "__main__":
    main()
