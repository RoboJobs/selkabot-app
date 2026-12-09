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
