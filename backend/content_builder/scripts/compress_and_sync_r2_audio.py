"""Audit, compress to delivery MP3 (mono, 24 kHz, 40 kbps), and replace in Cloudflare R2.

Safety guarantees:
- Replaces objects in-place under the exact same R2 `object_key` (no broken DB URLs).
- Skips files already meeting delivery spec (mono, 24 kHz, <= 42 kbps MP3).
- For `zh/audio/narration/de/`, prefers the matching local 40k file ONLY when
  its duration matches the R2 object within 0.15s (avoiding double lossy encode
  while guaranteeing caption-timeline sync).
- Verifies every transcoded file with `ffprobe` (duration match + encoding compliance)
  and HEAD-verifies every R2 upload (exact size + `audio/mpeg`).
- Optionally mirrors updated bytes back to matching local folders (`intro`,
  `japanese-foundations`, `IC/output_audio/lesson*`, `MNN/output_audio/lesson*`).

Usage:
    python backend/content_builder/scripts/compress_and_sync_r2_audio.py --dry-run
    python backend/content_builder/scripts/compress_and_sync_r2_audio.py --apply
    python backend/content_builder/scripts/compress_and_sync_r2_audio.py --apply --groups intro,foundations
"""
from __future__ import annotations

import argparse
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

load_dotenv(BACKEND_DIR / ".env")

from content_builder.core.audio_encoding import (  # noqa: E402
    get_delivery_audio_settings,
    is_delivery_mp3_compliant,
    probe_audio_info,
    transcode_to_delivery_mp3,
)
from services.storage.r2_storage import R2Storage  # noqa: E402

INTRO_LOCAL_DIR = REPO_ROOT / "frontend" / "public" / "audio" / "intro"
FOUNDATIONS_LOCAL_DIR = REPO_ROOT / "frontend" / "public" / "audio" / "japanese-foundations"
IC_DE_LOCAL_DIR = BACKEND_DIR / "content_builder" / "zh" / "integrated_chinese" / "artifacts" / "output_audio" / "de"
IC_LESSON_LOCAL_DIR = BACKEND_DIR / "content_builder" / "zh" / "integrated_chinese" / "artifacts" / "output_audio"
MNN_LESSON_LOCAL_DIR = BACKEND_DIR / "content_builder" / "ja" / "minna_no_nihongo" / "artifacts" / "output_audio"

DEFAULT_GROUPS = ("intro", "foundations", "de_narration", "zh_lessons", "ja_lessons")
_LOCAL_SYNC_LOCK = threading.Lock()


def _index_local_mp3s(root: Path) -> dict[str, Path]:
    if not root.is_dir():
        return {}
    return {p.name: p for p in root.rglob("*.mp3")}


def _local_mirror_path(object_key: str) -> Path | None:
    if object_key.startswith("zh/audio/intro/"):
        rel = object_key.removeprefix("zh/audio/intro/")
        return INTRO_LOCAL_DIR / rel
    if object_key.startswith("ja/audio/foundations/"):
        rel = object_key.removeprefix("ja/audio/foundations/")
        return FOUNDATIONS_LOCAL_DIR / rel
    parts = object_key.split("/")
    if object_key.startswith("zh/audio/lesson") and len(parts) == 4:
        # zh/audio/{lesson_folder}/{sentences|full}/{filename}
        return IC_LESSON_LOCAL_DIR / parts[2] / parts[3]
    if object_key.startswith("ja/audio/lesson") and len(parts) == 4:
        # ja/audio/{lesson_folder}/{sentences|full}/{filename}
        return MNN_LESSON_LOCAL_DIR / parts[2] / parts[3]
    return None


def _list_group_keys(r2: R2Storage, groups: list[str], de_local_map: dict[str, Path]) -> list[tuple[str, str, int]]:
    client = r2._get_client()
    paginator = client.get_paginator("list_objects_v2")
    wanted = set(groups)
    items: list[tuple[str, str, int]] = []

    def scan(prefix: str, group: str, only_larger_than_local: bool = False) -> None:
        for page in paginator.paginate(Bucket=r2.bucket, Prefix=prefix):
            for obj in page.get("Contents", []):
                key = obj["Key"]
                if not key.lower().endswith(".mp3"):
                    continue
                size = int(obj["Size"])
                if only_larger_than_local:
                    name = key.rsplit("/", 1)[-1]
                    lp = de_local_map.get(name)
                    if not lp or size <= lp.stat().st_size + 1000:
                        continue
                items.append((group, key, size))

    if "intro" in wanted:
        scan("zh/audio/intro/", "intro")
    if "foundations" in wanted:
        scan("ja/audio/foundations/", "foundations")
    if "de_narration" in wanted:
        scan("zh/audio/narration/de/", "de_narration", only_larger_than_local=True)
    if "zh_lessons" in wanted:
        scan("zh/audio/lesson", "zh_lessons")
    if "ja_lessons" in wanted:
        scan("ja/audio/lesson", "ja_lessons")
    return items


def _process_one(
    *,
    group: str,
    object_key: str,
    r2_size: int,
    apply: bool,
    settings: dict[str, Any],
    de_local_map: dict[str, Path],
    bucket: str,
    endpoint: str,
    access_key_id: str,
    secret_access_key: str,
) -> dict[str, Any]:
    # Per-thread boto3 client via R2Storage instance for thread safety.
    r2 = R2Storage(
        account_id=endpoint.split("//", 1)[1].split(".", 1)[0],
        access_key_id=access_key_id,
        secret_access_key=secret_access_key,
        bucket=bucket,
    )
    client = r2._get_client()

    with tempfile.TemporaryDirectory() as td:
        tmp_dir = Path(td)
        src_path = tmp_dir / "source.mp3"
        out_path = tmp_dir / "out.mp3"
        client.download_file(bucket, object_key, str(src_path))

        compliant, src_info = is_delivery_mp3_compliant(
            src_path,
            sample_rate=settings["sample_rate"],
            channels=settings["channels"],
            max_bitrate_bps=settings["max_bitrate_bps"],
        )
        if compliant:
            return {
                "group": group,
                "key": object_key,
                "status": "already_ok",
                "before": r2_size,
                "after": r2_size,
                "source_mode": "skip",
            }

        source_mode = "transcode_r2"
        upload_path = out_path
        src_dur = src_info["duration"]

        # Prefer matching local 40k file for German narration to avoid double lossy encode.
        if group == "de_narration":
            name = object_key.rsplit("/", 1)[-1]
            lp = de_local_map.get(name)
            if lp and lp.is_file():
                loc_ok, loc_info = is_delivery_mp3_compliant(
                    lp,
                    sample_rate=settings["sample_rate"],
                    channels=settings["channels"],
                    max_bitrate_bps=settings["max_bitrate_bps"],
                )
                if loc_ok and abs(loc_info["duration"] - src_dur) <= 0.15:
                    upload_path = lp
                    out_info = loc_info
                    source_mode = "local_40k"

        if upload_path == out_path:
            out_info = transcode_to_delivery_mp3(
                src_path,
                out_path,
                bitrate=settings["bitrate"],
                sample_rate=settings["sample_rate"],
                channels=settings["channels"],
            )
            out_ok, out_info = is_delivery_mp3_compliant(
                out_path,
                sample_rate=settings["sample_rate"],
                channels=settings["channels"],
                max_bitrate_bps=settings["max_bitrate_bps"],
            )
            if not out_ok:
                raise RuntimeError(f"Transcoded output still non-compliant for {object_key}: {out_info}")
            if abs(out_info["duration"] - src_dur) > 0.25:
                raise RuntimeError(
                    f"Duration drift too large for {object_key}: src={src_dur:.3f}s out={out_info['duration']:.3f}s"
                )

        after_size = upload_path.stat().st_size
        if after_size >= r2_size and src_info["codec_name"] == "mp3" and src_info["sample_rate"] == settings["sample_rate"] and src_info["channels"] == settings["channels"]:
            return {
                "group": group,
                "key": object_key,
                "status": "skipped_not_smaller",
                "before": r2_size,
                "after": r2_size,
                "source_mode": "skip",
            }

        if apply:
            r2.upload_file(upload_path, object_key, content_type="audio/mpeg")
            meta = r2.get_object_metadata(object_key)
            if meta["content_length"] != after_size:
                raise RuntimeError(
                    f"R2 HEAD size mismatch for {object_key}: {meta['content_length']} != {after_size}"
                )
            if meta["content_type"] != "audio/mpeg":
                raise RuntimeError(
                    f"R2 ContentType mismatch for {object_key}: {meta['content_type']}"
                )
            mirror = _local_mirror_path(object_key)
            if mirror is not None and mirror.parent.is_dir():
                with _LOCAL_SYNC_LOCK:
                    tmp_mirror = mirror.with_suffix(".sync_tmp.mp3")
                    tmp_mirror.write_bytes(upload_path.read_bytes())
                    tmp_mirror.replace(mirror)

        return {
            "group": group,
            "key": object_key,
            "status": "updated" if apply else "would_update",
            "before": r2_size,
            "after": after_size,
            "source_mode": source_mode,
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="Compress non-compliant R2 MP3 audio to 24kHz mono 40k and update in-place")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="Inspect and report potential savings without uploading")
    mode.add_argument("--apply", action="store_true", help="Compress and replace objects in R2 (and local mirrors)")
    parser.add_argument(
        "--groups",
        default=",".join(DEFAULT_GROUPS),
        help=f"Comma-separated groups (default: {','.join(DEFAULT_GROUPS)})",
    )
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()

    groups = [g.strip() for g in args.groups.split(",") if g.strip()]
    settings = get_delivery_audio_settings()
    r2 = R2Storage.from_env()
    de_local_map = _index_local_mp3s(IC_DE_LOCAL_DIR) if "de_narration" in groups else {}

    print(
        f"Delivery spec: {settings['channels']}ch, {settings['sample_rate']}Hz, {settings['bitrate']} "
        f"(max {settings['max_bitrate_bps']} bps) | bucket={r2.bucket} | groups={groups} | apply={args.apply}",
        flush=True,
    )
    started = time.monotonic()
    items = _list_group_keys(r2, groups, de_local_map)
    total_before_listed = sum(sz for _, _, sz in items)
    print(f"Queued {len(items)} MP3 objects ({total_before_listed / 1024 / 1024:.2f} MB) for inspection...", flush=True)

    summary: dict[str, dict[str, int]] = {}
    errors: list[tuple[str, str]] = []
    done = 0

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {
            pool.submit(
                _process_one,
                group=group,
                object_key=key,
                r2_size=sz,
                apply=args.apply,
                settings=settings,
                de_local_map=de_local_map,
                bucket=r2.bucket,
                endpoint=r2._endpoint,
                access_key_id=r2.access_key_id,
                secret_access_key=r2.secret_access_key,
            ): (group, key)
            for group, key, sz in items
        }
        for future in as_completed(futures):
            group, key = futures[future]
            done += 1
            try:
                res = future.result()
                st = summary.setdefault(
                    group,
                    {"total": 0, "updated": 0, "already_ok": 0, "local_40k": 0, "before": 0, "after": 0},
                )
                st["total"] += 1
                st["before"] += res["before"]
                st["after"] += res["after"]
                if res["status"] in ("updated", "would_update"):
                    st["updated"] += 1
                    if res["source_mode"] == "local_40k":
                        st["local_40k"] += 1
                else:
                    st["already_ok"] += 1
            except Exception as exc:
                errors.append((key, str(exc)))
                print(f"  [ERROR] {key}: {exc}", flush=True)

            if done % 250 == 0 or done == len(items):
                print(f"  progress {done}/{len(items)} (errors={len(errors)})", flush=True)

    print("\n=== SUMMARY ===", flush=True)
    grand_before = grand_after = grand_updated = 0
    for g in groups:
        st = summary.get(g)
        if not st:
            continue
        saved = st["before"] - st["after"]
        pct = (saved / st["before"] * 100.0) if st["before"] else 0.0
        grand_before += st["before"]
        grand_after += st["after"]
        grand_updated += st["updated"]
        print(
            f"  {g:14s}: total={st['total']:4d} updated={st['updated']:4d} (local_40k={st['local_40k']:3d}) "
            f"already_ok={st['already_ok']:4d} | {st['before']/1024/1024:6.2f} MB -> {st['after']/1024/1024:6.2f} MB "
            f"(saved {saved/1024/1024:6.2f} MB / {pct:.1f}%)",
            flush=True,
        )
    grand_saved = grand_before - grand_after
    grand_pct = (grand_saved / grand_before * 100.0) if grand_before else 0.0
    print(
        f"  {'TOTAL':14s}: updated={grand_updated:4d} | {grand_before/1024/1024:6.2f} MB -> {grand_after/1024/1024:6.2f} MB "
        f"(saved {grand_saved/1024/1024:6.2f} MB / {grand_pct:.1f}%) in {time.monotonic() - started:.1f}s | errors={len(errors)}",
        flush=True,
    )
    if errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
