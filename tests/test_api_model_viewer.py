"""Tests for the 3D model viewer endpoint (`GET /api/composite/model-gltf`, api/model_viewer.py).

Unit tests seed the download cache with a model built in-process (OpenStudio's example model), so they
need no network; the integration test translates a real published ComStock building from OEDI.
"""

import gzip
import json
import zipfile
from pathlib import Path

import openstudio
import pytest
from fastapi.testclient import TestClient

import api.main as main_module
from api import model_viewer
from api.config import Settings
from api.main import app
from api.services import ServiceError
from building_energy_profiles.comstock import ComStockProcessor

# OpenStudio's example model: 24 surfaces + 2 sub-surfaces + 3 shading surfaces + 1 interior partition,
# one glTF mesh each.
EXAMPLE_MESHES = 30


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    # Same pattern as test_api_main.py: point the module-level settings at a throwaway cache dir.
    monkeypatch.setattr(main_module, "settings", Settings(cache_dir=tmp_path, default_state="DE", cors_origins=["http://localhost:4200"]))
    return TestClient(app)


@pytest.fixture(scope="module")
def example_osm() -> str:
    return str(openstudio.model.exampleModel())


def _window_filling_wall_osm(inset: float = 0.0005) -> str:
    """One wall whose window is inset only `inset` m from its edges -- the shape of ResStock's window
    walls, which OpenStudio 3.11 can't triangulate and whose glTF translation then segfaults."""
    model = openstudio.model.Model()
    space = openstudio.model.Space(model)

    def points(*xyz: tuple[float, float, float]) -> openstudio.Point3dVector:
        vec = openstudio.Point3dVector()
        for p in xyz:
            vec.append(openstudio.Point3d(*p))
        return vec

    wall = openstudio.model.Surface(points((2.5, 0, 0.6), (2.5, 0, 1.8), (0, 0, 1.8), (0, 0, 0.6)), model)
    wall.setSpace(space)
    i = inset
    window = openstudio.model.SubSurface(points((2.5 - i, 0, 0.6 + i), (2.5 - i, 0, 1.8 - i), (i, 0, 1.8 - i), (i, 0, 0.6 + i)), model)
    window.setSurface(wall)
    return str(model)


def _model_dir(cache: Path, product: str) -> Path:
    path = cache / product / "building_energy_models"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _seed_comstock(cache: Path, osm: str, bldg_id: int = 1) -> Path:
    path = _model_dir(cache, "comstock") / f"bldg{bldg_id:07d}-up00.osm.gz"
    path.write_bytes(gzip.compress(osm.encode()))
    return path


def _seed_resstock(cache: Path, members: dict[str, str], bldg_id: int = 1) -> Path:
    path = _model_dir(cache, "resstock") / f"bldg{bldg_id:07d}-up00.zip"
    with zipfile.ZipFile(path, "w") as zf:
        for name, text in members.items():
            zf.writestr(name, text)
    return path


class TestModelGltfEndpoint:
    @pytest.mark.unit
    def test_comstock_model_is_served_as_gltf(self, client: TestClient, tmp_path: Path, example_osm: str) -> None:
        # Validates: a cached ComStock .osm.gz is translated to glTF JSON with one mesh per drawn surface.
        _seed_comstock(tmp_path, example_osm)

        response = client.get("/api/composite/model-gltf", params={"product": "comstock", "bldg_id": 1, "upgrade": "0"})

        assert response.status_code == 200, response.text
        assert response.headers["content-type"] == "model/gltf+json"
        gltf = response.json()
        assert gltf["asset"]["version"] == "2.0"
        assert len(gltf["meshes"]) == EXAMPLE_MESHES

    @pytest.mark.unit
    def test_resstock_zip_uses_in_osm(self, client: TestClient, tmp_path: Path, example_osm: str) -> None:
        # Validates: ResStock archives are opened and their "in.osm" is the model translated.
        _seed_resstock(tmp_path, {"in.schedules.csv": "a,b\n", "home.xml": "<x/>", "in.osm": example_osm})

        response = client.get("/api/composite/model-gltf", params={"product": "resstock", "bldg_id": 1, "upgrade": "0"})

        assert response.status_code == 200, response.text
        assert len(response.json()["meshes"]) == EXAMPLE_MESHES

    @pytest.mark.unit
    def test_window_filling_its_wall_is_drawn(self, client: TestClient, tmp_path: Path) -> None:
        # Regression: ResStock bldg 1's window walls segfaulted OpenStudio's translator, killing the API
        # process; then the windows were dropped. The window is now shrunk a few mm and drawn in its wall.
        _seed_resstock(tmp_path, {"in.osm": _window_filling_wall_osm()})

        response = client.get("/api/composite/model-gltf", params={"product": "resstock", "bldg_id": 1, "upgrade": "0"})

        assert response.status_code == 200, response.text
        assert sorted(m["name"] for m in response.json()["materials"]) == ["Wall", "Window"]

    @pytest.mark.unit
    def test_window_too_big_for_its_wall_is_dropped(self, client: TestClient, tmp_path: Path) -> None:
        # Validates: a window that a 2 cm inset can't fit (here 3 cm past every wall edge) is left out
        # rather than crashing the translator. Regression: the insets used to add up (2+5+10+20 = 37 mm),
        # which kept this window.
        _seed_resstock(tmp_path, {"in.osm": _window_filling_wall_osm(inset=-0.03)})

        response = client.get("/api/composite/model-gltf", params={"product": "resstock", "bldg_id": 1, "upgrade": "0"})

        assert response.status_code == 200, response.text
        assert [m["name"] for m in response.json()["materials"]] == ["Wall"]

    @pytest.mark.unit
    def test_translator_crash_is_a_clear_error(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        # Validates: any other native crash in the translator fails one request, not the whole API.
        monkeypatch.setattr(model_viewer, "_TRANSLATE", "import os, signal; os.kill(os.getpid(), signal.SIGSEGV)")
        out = tmp_path / "bldg.gltf"

        with pytest.raises(ServiceError, match="could not translate"):
            model_viewer.osm_to_gltf("unused", out)

        assert list(tmp_path.iterdir()) == []

    @pytest.mark.unit
    def test_second_request_is_served_from_cache(self, client: TestClient, tmp_path: Path, example_osm: str) -> None:
        # Validates: translation happens once; later requests never re-read the downloaded model.
        archive = _seed_comstock(tmp_path, example_osm)
        params = {"product": "comstock", "bldg_id": 1, "upgrade": "0"}
        first = client.get("/api/composite/model-gltf", params=params)
        archive.write_bytes(b"not a gzip file")  # would fail if it were read again

        second = client.get("/api/composite/model-gltf", params=params)

        assert first.status_code == second.status_code == 200
        assert second.content == first.content
        assert list(archive.parent.glob("*.tmp")) == []

    @pytest.mark.unit
    def test_changed_translator_retranslates_cached_models(
        self, client: TestClient, tmp_path: Path, example_osm: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Regression: cached glTFs were keyed only by building/upgrade, so a translator fix (e.g. drawing
        # ResStock windows) never reached buildings already viewed.
        params = {"product": "comstock", "bldg_id": 1, "upgrade": "0"}
        _seed_comstock(tmp_path, example_osm)
        assert client.get("/api/composite/model-gltf", params=params).status_code == 200

        monkeypatch.setattr(model_viewer, "_TRANSLATE", model_viewer._TRANSLATE.replace("(0.002, 0.005, 0.01, 0.02)", "(0.003,)"))
        response = client.get("/api/composite/model-gltf", params=params)

        assert response.status_code == 200
        assert len(list((tmp_path / "comstock" / "building_energy_models").glob("*.gltf"))) == 2

    @pytest.mark.unit
    def test_missing_published_model_is_a_clear_error(self, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
        # Regression: download_file() only logs a non-200 response, which surfaced as an opaque 500.
        monkeypatch.setattr(ComStockProcessor, "download_file", lambda *_: None)

        response = client.get("/api/composite/model-gltf", params={"product": "comstock", "bldg_id": 7, "upgrade": "0"})

        assert response.status_code == 400
        assert "No published model found for comstock building 7" in response.json()["error"]

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "params",
        [
            {"product": "not-a-product", "bldg_id": 1},
            {"product": "comstock", "bldg_id": 0},
            {"product": "comstock", "bldg_id": 1, "upgrade": "../1"},
            {"product": "comstock", "bldg_id": 1, "upgrade": "1234"},
        ],
    )
    def test_invalid_parameters_are_rejected(self, client: TestClient, params: dict[str, object]) -> None:
        # Validates: product, bldg_id and upgrade are checked before anything touches the cache path.
        response = client.get("/api/composite/model-gltf", params=params)

        assert response.status_code == 422


class TestModelViewerHelpers:
    @pytest.mark.unit
    def test_zip_without_osm_is_rejected(self, tmp_path: Path) -> None:
        # Validates: an archive with no model gives a ServiceError naming the file, not a KeyError.
        archive = _seed_resstock(tmp_path, {"home.xml": "<x/>"})

        with pytest.raises(ServiceError, match="contains no OpenStudio model"):
            model_viewer.read_osm_text(archive)

    @pytest.mark.unit
    def test_unreadable_osm_leaves_no_partial_file(self, tmp_path: Path) -> None:
        # Validates: a failed translation raises and leaves neither the glTF nor a temp file behind.
        out = tmp_path / "out" / "bldg.gltf"

        with pytest.raises(ServiceError, match="could not read"):
            model_viewer.osm_to_gltf("this is not an OpenStudio model", out)

        assert not out.exists()
        assert not out.parent.exists() or list(out.parent.iterdir()) == []


class TestModelGltfIntegration:
    @pytest.mark.integration
    def test_real_comstock_building_translates(self, client: TestClient) -> None:
        # Validates: a real published ComStock model downloads from OEDI and translates (bldg 1 has 144
        # surfaces, 28 sub-surfaces and no shading surfaces in the 2025 release 3).
        response = client.get("/api/composite/model-gltf", params={"product": "comstock", "bldg_id": 1, "upgrade": "0"})

        assert response.status_code == 200, response.text
        meshes = json.loads(response.content)["meshes"]
        assert len(meshes) == 144 + 28
