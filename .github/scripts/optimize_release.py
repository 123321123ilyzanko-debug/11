#!/usr/bin/env python3
import json, os, pathlib, shutil, subprocess, sys, urllib.request, zipfile

OWNER_REPO = os.environ.get("GITHUB_REPOSITORY", "123321123ilyzanko-debug/11")
TAG = os.environ.get("RELEASE_TAG", "v1")
MAX_MB = int(os.environ.get("MAX_ASSET_MB", "1200"))
ROOT = pathlib.Path("work")
DOWNLOADS = ROOT / "downloads"
EXTRACT = ROOT / "extracted"
OUT = pathlib.Path("optimized")
for p in (DOWNLOADS, EXTRACT, OUT):
    p.mkdir(parents=True, exist_ok=True)

GROUPS = {
    "oaks": ["oak"],
    "pines": ["pine", "tiered-pine"],
    "firs": ["fir_"],
    "searsia": ["searsia_"],
    "shrubs": ["didelta", "othonna", "rooibos", "shrub_"],
    "other-trees": ["island_tree", "tree_small", "low-poly"],
}
def group_for(name):
    low = name.lower()
    for group, tokens in GROUPS.items():
        if any(t in low for t in tokens):
            return group
    return "unclassified"

def fetch(url, dest):
    req = urllib.request.Request(url, headers={"User-Agent": "plant-model-optimizer"})
    with urllib.request.urlopen(req, timeout=180) as response, open(dest, "wb") as f:
        shutil.copyfileobj(response, f, length=1024 * 1024)

api = f"https://api.github.com/repos/{OWNER_REPO}/releases/tags/{TAG}"
req = urllib.request.Request(api, headers={"User-Agent": "plant-model-optimizer", "Accept": "application/vnd.github+json"})
with urllib.request.urlopen(req, timeout=60) as r:
    release = json.load(r)

report = []
for asset in release.get("assets", []):
    name = asset["name"]
    size_mb = asset["size"] / (1024 * 1024)
    if size_mb > MAX_MB:
        report.append({"asset": name, "status": "skipped_size_limit", "size_mb": round(size_mb, 1)})
        print(f"SKIP {name}: {size_mb:.1f} MB exceeds limit {MAX_MB} MB", flush=True)
        continue
    group = group_for(name)
    local = DOWNLOADS / name
    print(f"DOWNLOAD {name} ({size_mb:.1f} MB)", flush=True)
    try:
        fetch(asset["browser_download_url"], local)
        candidates = []
        if name.lower().endswith(".zip"):
            dest = EXTRACT / pathlib.Path(name).stem
            dest.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(local) as z:
                for info in z.infolist():
                    target = (dest / info.filename).resolve()
                    if not str(target).startswith(str(dest.resolve()) + os.sep) and target != dest.resolve():
                        raise RuntimeError("Unsafe path in ZIP")
                z.extractall(dest)
            candidates = [p for p in dest.rglob("*") if p.is_file() and p.suffix.lower() in (".glb", ".gltf")]
        elif local.suffix.lower() in (".glb", ".gltf"):
            candidates = [local]
        else:
            report.append({"asset": name, "status": "unsupported_archive"})
            continue

        if not candidates:
            report.append({"asset": name, "status": "no_glb_or_gltf_found"})
            continue

        for idx, source in enumerate(candidates, 1):
            stem = pathlib.Path(name).stem
            if len(candidates) > 1:
                stem += f"_{idx}_{source.stem}"
            target_dir = OUT / group
            target_dir.mkdir(parents=True, exist_ok=True)
            target = target_dir / f"{stem}_optimized.glb"
            cmd = [
                "gltf-transform", "optimize", str(source), str(target),
                "--simplify", "false",
                "--compress", "false",
                "--texture-compress", "webp",
            ]
            print("OPTIMIZE", source, "->", target, flush=True)
            try:
                subprocess.run(cmd, check=True)
                if not target.is_file() or target.stat().st_size == 0:
                    raise RuntimeError("Optimizer did not create a non-empty output file")

                # Re-open the generated GLB to catch malformed output before packaging.
                subprocess.run(
                    ["gltf-transform", "inspect", str(target)],
                    check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True
                )
                report.append({"asset": name, "model": str(source), "status": "optimized_and_reopened",
                               "input_mb": round(source.stat().st_size / 1048576, 1),
                               "output_mb": round(target.stat().st_size / 1048576, 1),
                               "group": group})
            except Exception as e:
                # A standalone .gltf may depend on sibling .bin/image files.
                # Copying only the .gltf would create a broken fallback, so keep
                # fallback copies only for self-contained .glb inputs.
                if source.suffix.lower() == ".glb":
                    fallback = target_dir / f"{stem}_ORIGINAL_unoptimized.glb"
                    shutil.copy2(source, fallback)
                    fallback_status = "optimization_failed_original_glb_kept"
                else:
                    fallback_status = "optimization_failed_source_remains_in_release"
                report.append({"asset": name, "model": str(source), "status": fallback_status,
                               "error": str(e), "group": group})
    except Exception as e:
        print(f"ERROR {name}: {e}", flush=True)
        report.append({"asset": name, "status": "download_or_extract_failed", "error": str(e)})

(OUT / "optimization-report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
for group_dir in [p for p in OUT.iterdir() if p.is_dir()]:
    archive = pathlib.Path(f"{group_dir}.zip")
    print(f"PACKAGE {archive}", flush=True)
    shutil.make_archive(str(group_dir), "zip", root_dir=group_dir)
print(json.dumps(report, indent=2))
if not any(x.get("status") == "optimized_and_reopened" for x in report):
    sys.exit("No models were optimized successfully.")
