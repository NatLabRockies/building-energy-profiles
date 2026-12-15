"""Turn one building's published energy model into glTF for the webapp's 3D model viewer.

ComStock publishes a gzipped OpenStudio model (".osm.gz"); ResStock publishes a ".zip" archive that holds
the OSM ("in.osm") with its supporting files. Either way the OSM is translated once with OpenStudio's own
glTF forward translator and the result is cached next to the downloaded model file, so later requests for
the same building/upgrade are served straight from disk.
"""

from __future__ import annotations

import gzip
import hashlib
import importlib.metadata
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from api import services
from api.config import Settings
from api.services import ServiceError


def read_osm_text(archive: Path) -> str:
    """Return the OSM text inside a downloaded ComStock ".osm.gz" or ResStock ".zip" model file."""
    if archive.name.endswith(".osm.gz"):
        return gzip.decompress(archive.read_bytes()).decode("utf-8")
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as zf:
            names = [n for n in zf.namelist() if n.endswith(".osm")]
            if not names:
                raise ServiceError(f"{archive.name} contains no OpenStudio model (.osm)")
            # ResStock archives hold exactly one, "in.osm"; prefer it if a future archive holds more.
            name = "in.osm" if "in.osm" in names else sorted(names)[0]
            return zf.read(name).decode("utf-8")
    raise ServiceError(f"Unsupported building model file: {archive.name}")


# Run in a child process (OSM on stdin, glTF path as argv[1]): OpenStudio's translator can crash the
# interpreter outright on some published models, and that must not take the API down with it.
_TRANSLATE = r"""
import sys
import openstudio

model = openstudio.osversion.VersionTranslator().loadModelFromString(sys.stdin.read())
if not model.is_initialized():
    sys.exit(3)
model = model.get()
# ResStock wraps each window in a wall it fills to within about a millimetre. OpenStudio can't cut that hole
# and then segfaults translating the wall (WORKAROUND for NatLabRockies/OpenStudio#5736). Shrink such windows a few millimetres until the hole can be cut
# (a 2.5 m x 1.2 m window loses under 0.5% of its area at 2 mm); drop them only if that still fails.


def inset(sub, d):
    to_plane = openstudio.Transformation.alignFace(sub.vertices())
    flat = list(to_plane.inverse() * sub.vertices())
    shrunk = openstudio.buffer(openstudio.Point3dVector(flat[::-1]), -d, 1e-6)  # boost wants clockwise
    return shrunk.is_initialized() and sub.setVertices(to_plane * openstudio.Point3dVector(list(shrunk.get())[::-1]))


for surface in model.getSurfaces():
    subs = list(surface.subSurfaces())
    if not subs or surface.triangulation():
        continue
    originals = [list(sub.vertices()) for sub in subs]
    for d in (0.002, 0.005, 0.01, 0.02):  # each an absolute inset from the original window
        for sub, vertices in zip(subs, originals):
            sub.setVertices(openstudio.Point3dVector(vertices))
            inset(sub, d)
        if surface.triangulation():
            break
    else:
        for sub in subs:
            sub.remove()
# OpenStudio writes JSON glTF (with an embedded base64 buffer), which three.js's GLTFLoader reads as-is.
sys.exit(0 if openstudio.gltf.GltfForwardTranslator().modelToGLTF(model, openstudio.path(sys.argv[1])) else 4)
"""


def osm_to_gltf(osm_text: str, out_path: Path) -> None:
    """Translate OSM text to glTF at `out_path`, writing atomically so concurrent requests never see a
    partial file."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=out_path.parent, suffix=".gltf.tmp")
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        result = subprocess.run(
            [sys.executable, "-c", _TRANSLATE, str(tmp)], input=osm_text, capture_output=True, text=True, timeout=300, check=False
        )
        if result.returncode == 3:
            raise ServiceError("OpenStudio could not read this building's model")
        if result.returncode != 0:
            if "No module named 'openstudio'" in result.stderr:  # the viewer needs the optional "api" dependency group
                raise ServiceError("The 3D model viewer needs the OpenStudio Python bindings (`uv sync --group api`).")
            raise ServiceError(f"OpenStudio could not translate this building's model to glTF (exit code {result.returncode})")
        os.replace(tmp, out_path)
    except subprocess.TimeoutExpired as exc:
        raise ServiceError("OpenStudio took too long to translate this building's model") from exc
    finally:
        tmp.unlink(missing_ok=True)


def _translator_tag() -> str:
    """Short hash of the translation script and the installed OpenStudio version, put in cached glTF file
    names so a change to either makes every building's glTF be translated again on its next view."""
    try:
        os_version = importlib.metadata.version("openstudio")
    except importlib.metadata.PackageNotFoundError:
        os_version = "none"
    return hashlib.sha256(f"{os_version}\n{_TRANSLATE}".encode()).hexdigest()[:10]


def get_model_gltf(product: str, bldg_id: int, upgrade: str, settings: Settings) -> Path:
    """Return the cached glTF for one building/upgrade, downloading and translating its model on first use."""
    processor = services._build_processor(settings.cache_dir, product, settings.default_state, "All", "All", upgrade, None, None)
    model_dir = services._cache_dir_for_product(settings.cache_dir, product) / "building_energy_models"
    # shortcut: glTFs from older translator tags stay on disk until the cache dir is cleared.
    gltf_path = model_dir / f"{processor.model_file_name(bldg_id, upgrade)}.{_translator_tag()}.gltf"
    if gltf_path.exists():
        return gltf_path
    try:
        archive = processor.download_building_model(bldg_id, model_dir, upgrade)
    except Exception as exc:
        raise ServiceError(f"Could not download the model for {product} building {bldg_id} (upgrade {upgrade}): {exc}") from exc
    if not archive.exists():  # download_file() only logs a non-200 response, it doesn't raise
        raise ServiceError(f"No published model found for {product} building {bldg_id} (upgrade {upgrade})")
    osm_to_gltf(read_osm_text(archive), gltf_path)
    return gltf_path
