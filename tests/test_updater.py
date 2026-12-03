import hashlib
import os
from types import SimpleNamespace

import httpx
import pytest

from tandem.system import updater


@pytest.fixture
def release_payload():
    binary = b"verified new AppImage"
    name = "Tandem-1.2.0-x86_64.AppImage"
    digest = hashlib.sha256(binary).hexdigest()
    release = {"tag_name": "v1.2.0", "draft": False, "prerelease": False, "assets": [
        {"name": name, "digest": f"sha256:{digest}", "size": len(binary),
         "browser_download_url": f"https://github.com/kaorii-ako/Tandem/releases/download/v1.2.0/{name}"},
        {"name": name + ".sha256",
         "browser_download_url": f"https://github.com/kaorii-ako/Tandem/releases/download/v1.2.0/{name}.sha256"},
    ]}
    checksum = f"{digest}  {name}\n"
    return binary, release, checksum


def transport_for(release, binary, checksum):
    def request(req):
        if req.url == httpx.URL(updater.RELEASE_URL):
            return httpx.Response(200, json=release)
        if req.url.path.endswith(".sha256"):
            return httpx.Response(200, text=checksum)
        if req.url.path.endswith(".AppImage"):
            return httpx.Response(200, content=binary)
        return httpx.Response(404)
    return httpx.MockTransport(request)


def test_appimage_update_checks_digest_checksum_and_smokes_before_replace(tmp_path, release_payload, monkeypatch):
    binary, release, checksum = release_payload
    monkeypatch.setattr(updater.platform, "system", lambda: "Linux")
    monkeypatch.setattr(updater.platform, "machine", lambda: "x86_64")
    appimage = tmp_path / "Tandem.AppImage"
    appimage.write_bytes(b"old app")
    appimage.chmod(0o755)
    smoke_calls = []

    def smoke(args, **kwargs):
        smoke_calls.append((args, kwargs))
        return SimpleNamespace(returncode=0, stdout="tandem 1.2.0\n")

    version = updater.check_and_install(
        appimage, "1.0.2", transport=transport_for(release, binary, checksum), run=smoke)

    assert version == "1.2.0"
    assert appimage.read_bytes() == binary
    assert os.access(appimage, os.X_OK)
    assert not (tmp_path / ".Tandem.AppImage.1.2.0.update").exists()
    assert smoke_calls and smoke_calls[0][1]["timeout"] == 45


def test_appimage_update_refuses_mismatched_release_checksum(tmp_path, release_payload, monkeypatch):
    binary, release, _ = release_payload
    monkeypatch.setattr(updater.platform, "system", lambda: "Linux")
    monkeypatch.setattr(updater.platform, "machine", lambda: "x86_64")
    appimage = tmp_path / "Tandem.AppImage"
    appimage.write_bytes(b"installed version")
    bad_checksum = "0" * 64 + "  Tandem-1.2.0-x86_64.AppImage\n"

    with pytest.raises(ValueError, match="checksum disagrees"):
        updater.check_and_install(appimage, "1.0.2",
                                  transport=transport_for(release, binary, bad_checksum))
    assert appimage.read_bytes() == b"installed version"


def test_appimage_update_refuses_corrupt_download(tmp_path, release_payload, monkeypatch):
    binary, release, checksum = release_payload
    monkeypatch.setattr(updater.platform, "system", lambda: "Linux")
    monkeypatch.setattr(updater.platform, "machine", lambda: "x86_64")
    appimage = tmp_path / "Tandem.AppImage"
    appimage.write_bytes(b"installed version")
    with pytest.raises(ValueError, match="failed its SHA-256/size check"):
        updater.check_and_install(appimage, "1.0.2",
                                  transport=transport_for(release, b"x" * len(binary), checksum))
    assert appimage.read_bytes() == b"installed version"
    assert not (tmp_path / ".Tandem.AppImage.1.2.0.update").exists()


def test_appimage_update_smoke_failure_keeps_installed_image(tmp_path, release_payload, monkeypatch):
    binary, release, checksum = release_payload
    monkeypatch.setattr(updater.platform, "system", lambda: "Linux")
    monkeypatch.setattr(updater.platform, "machine", lambda: "x86_64")
    appimage = tmp_path / "Tandem.AppImage"
    appimage.write_bytes(b"installed version")
    def fake_run(*args, **kwargs):
        return SimpleNamespace(returncode=1, stdout="")

    with pytest.raises(ValueError, match="did not pass its version smoke test"):
        updater.check_and_install(appimage, "1.0.2",
                                  transport=transport_for(release, binary, checksum), run=fake_run)
    assert appimage.read_bytes() == b"installed version"
    assert not (tmp_path / ".Tandem.AppImage.1.2.0.update").exists()


def test_appimage_update_requires_release_digest_and_skips_flatpak(tmp_path, release_payload, monkeypatch):
    binary, release, checksum = release_payload
    monkeypatch.setattr(updater.platform, "system", lambda: "Linux")
    monkeypatch.setattr(updater.platform, "machine", lambda: "x86_64")
    appimage = tmp_path / "Tandem.AppImage"
    appimage.write_bytes(b"installed version")
    monkeypatch.setenv("FLATPAK_ID", "io.github.kaorii_ako.Tandem")
    assert updater.check_and_install(appimage, "1.0.2",
                                    transport=transport_for(release, binary, checksum)) is None
    monkeypatch.delenv("FLATPAK_ID")
    release["assets"][0].pop("digest")
    with pytest.raises(ValueError, match="missing a GitHub SHA-256 digest"):
        updater.check_and_install(appimage, "1.0.2",
                                  transport=transport_for(release, binary, checksum))


def test_appimage_update_skips_when_current_is_latest(tmp_path, release_payload, monkeypatch):
    binary, release, checksum = release_payload
    monkeypatch.setattr(updater.platform, "system", lambda: "Linux")
    monkeypatch.setattr(updater.platform, "machine", lambda: "x86_64")
    appimage = tmp_path / "Tandem.AppImage"
    appimage.write_bytes(b"installed version")
    assert updater.check_and_install(appimage, "1.2.0",
                                    transport=transport_for(release, binary, checksum)) is None
    assert appimage.read_bytes() == b"installed version"
