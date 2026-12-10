"""Which local files sync_uploads sends to the bucket (no network: R2 is faked)."""

from sw import sync_uploads as s


def test_tpv_originals_and_take_manifests_are_never_uploaded(monkeypatch, tmp_path):
    folder = tmp_path / "event"
    folder.mkdir()
    names = [
        "20261209_152951_fpv_GX010123_original.mp4",
        "20261209_152951_fpv_GX010123_watermarked.mp4",
        "20261209_152951_tpv_GX010045_original.mp4",
        "20261209_152951_take.json",
    ]
    for name in names:
        (folder / name).write_bytes(b"x")
    uploaded = []
    monkeypatch.setattr(s, "incomplete_uploads", lambda: [])
    monkeypatch.setattr(s, "list_objects", lambda: {})
    monkeypatch.setattr(s, "is_complete_render", lambda path: True)
    monkeypatch.setattr(s, "upload_video", lambda path, key: uploaded.append(key))
    summary = s.sync_uploads(tmp_path, "event")
    assert uploaded == ["event/20261209_152951_fpv_GX010123_watermarked.mp4"]
    assert summary.uploaded == uploaded


def test_videos_without_customer_consent_stay_local(monkeypatch, tmp_path):
    from sw.kiosk import consent

    folder = tmp_path / "event"
    folder.mkdir()
    for stamp in ("20261211_100000", "20261211_110000", "20261211_120000"):
        (folder / f"{stamp}_fpv_GX01_watermarked.mp4").write_bytes(b"x")
    (folder / "20261209_090000_fpv_GX01_watermarked.mp4").write_bytes(b"x")  # old
    consent.write_consent(folder, "20261211_100000", consent.ACCEPTED)
    consent.write_consent(folder, "20261211_110000", consent.DECLINED)
    consent.write_consent(folder, "20261211_120000", consent.PENDING)
    uploaded = []
    monkeypatch.setattr(s, "incomplete_uploads", lambda: [])
    monkeypatch.setattr(s, "list_objects", lambda: {})
    monkeypatch.setattr(s, "is_complete_render", lambda path: True)
    monkeypatch.setattr(s, "upload_video", lambda path, key: uploaded.append(key))
    summary = s.sync_uploads(tmp_path, "event")
    assert sorted(uploaded) == [
        "event/20261209_090000_fpv_GX01_watermarked.mp4",
        "event/20261211_100000_fpv_GX01_watermarked.mp4",
    ]
    assert len(summary.no_consent) == 2
