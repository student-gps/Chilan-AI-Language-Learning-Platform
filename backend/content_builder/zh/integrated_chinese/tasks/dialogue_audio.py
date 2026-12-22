import hashlib
import hmac
import json
import os
import time
import uuid
import base64
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import sys

import requests

BACKEND_DIR = Path(__file__).resolve().parents[4]
if str(BACKEND_DIR) not in sys.path:
    sys.path.append(str(BACKEND_DIR))

from config.env import get_env, get_env_float, get_env_int
from content_builder.core.artifacts import fingerprint, file_digest
from content_builder.core.audio_encoding import (
    DELIVERY_AUDIO_SAMPLE_RATE,
    ensure_delivery_mp3,
    ffmpeg_mp3_args,
)


class Task4BLessonAudioRenderer:
    HOST = "tts.tencentcloudapi.com"
    ENDPOINT = f"https://{HOST}"
    SERVICE = "tts"
    VERSION = "2019-08-23"
    ALGORITHM = "TC3-HMAC-SHA256"
    DEFAULT_ROLE_VOICE_MAP = {
        # ── 第一册主要角色 ───────────────────────────────────────────────────
        "王朋":     601011,   # 男，大学生
        "李友":     601009,   # 女，大学生
        "高文中":   601008,   # 男，中年
        "高小音":   601013,   # 女
        "白英爱":   601010,   # 女，大学生
        "常老师":   601013,   # 女，老师
        "王红":     601010,   # 女
        "海伦":     501004,   # 女，外籍
        "费先生":   501005,   # 男，外籍
        "王朋的父母": 501005, # 男声代表父母

        # ── 第二册主要角色 ───────────────────────────────────────────────────
        "张天明":   601011,   # 男，大学生（复用王朋音色）
        "丽莎":     501004,   # 女，美国留学生（复用海伦音色，外籍感）
        "柯林":     601008,   # 男，研究生（复用高文中音色）
        "林雪梅":   601010,   # 女，研究生（复用白英爱音色）
        "李哲":     601011,   # 男，大四（复用王朋音色）
        "李文":     601013,   # 女，二十多岁（复用高小音音色）
        "马克":     501005,   # 男，德国留学生（复用费先生音色，外籍感）
        "张天明的老表": 601008, # 男，年长表哥（复用高文中音色）
        "林雪梅的父母": 501005, # 父母（复用王朋的父母音色）

        # ── 第二册后期 / 别名 ──────────────────────────────────────────────
        "天明":         601011,  # 张天明简称，男大学生
        "雪梅":         601010,  # 林雪梅简称，女研究生
        "舅舅":         601008,  # 男，中年长辈（复用高文中音色）
        "舅妈":         601013,  # 女，中年长辈（复用常老师音色）
        "朋友":         601011,  # 泛指朋友，默认男声
        "林雪梅和朋友": 601010,  # 群体，以林雪梅音色代表
        "大家":         601013,  # 群体/旁白式表达，用女声
        "旁白":         601008,  # 叙事旁白，用中性男声

        # ── 通用功能性角色 / 旁白类 ────────────────────────────────────────
        "日记":         601013,  # 日记体旁白，女声
        "课文":         601008,  # 课文叙述旁白，中性男声

        # ── 服务业角色 ────────────────────────────────────────────────────
        "售货员":       601010,  # 女，商店售货员
        "服务员":       601010,  # 女，餐厅/酒店服务员
        "顾客":         601011,  # 男，顾客（泛指）
        "师傅":         601008,  # 男，中年（司机/工人）
        "医生":         601008,  # 男，中年医生
        "病人":         601011,  # 男，病人（泛指）
        "房东":         601008,  # 男，中年房东
        "天一旅行社":   601009,  # 女，旅行社客服

        # ── 家庭成员 ─────────────────────────────────────────────────────
        "爸爸":         601008,  # 男，中年父亲（复用高文中音色）
        "妈妈":         601013,  # 女，中年母亲（复用常老师音色）

        # ── 群体称呼 ─────────────────────────────────────────────────────
        "同学们":       601013,  # 群体，女声代表
        "众人":         601013,  # 群体，女声代表

        # ── 其他具名角色 ─────────────────────────────────────────────────
        "小白":         601011,  # 男，年轻角色
        "小红":         601010,  # 女，年轻角色
        "老师":         601013,  # 女，老师（泛指）
    }

    def __init__(
        self,
        secret_id: str | None = None,
        secret_key: str | None = None,
        voice_type: int | None = None,
        codec: str = "mp3",
        sample_rate: int = 16000,
        speed: float | None = None,
        volume: float = 0.0,
        model_type: int = 1,
        primary_language: int = 1,
        project_id: int = 0,
        sentence_gap_ms: int = 300,
        poll_interval_seconds: int = 3,
        request_timeout_seconds: int = 60,
        provider: str | None = None,
    ):
        raw_provider = (
            provider
            or get_env("TTS_FORCE_PROVIDER")
            or get_env("TTS_DIALOGUE_PROVIDER")
            or get_env("TTS_LESSON_AUDIO_PROVIDER_ZH")
            or get_env("TTS_LESSON_AUDIO_PROVIDER")
            or "tencent_tts"
        ).strip().lower()
        if raw_provider in {"voicestudio", "omnivoice"}:
            self.provider = "voicestudio"
        elif raw_provider in {"tencent", "tencent_tts"}:
            self.provider = "tencent_tts"
        else:
            self.provider = raw_provider or "tencent_tts"

        self.secret_id = (secret_id or get_env("TTS_TENCENT_SECRET_ID", default="") or "").strip()
        self.secret_key = (secret_key or get_env("TTS_TENCENT_SECRET_KEY", default="") or "").strip()
        self.voice_type = voice_type or get_env_int("TTS_TENCENT_DEFAULT_VOICE_TYPE", default=301001)
        self.role_voice_map = self._load_role_voice_map()
        self.voicestudio_role_map = self._load_voicestudio_role_map()
        self.codec = codec
        self.sample_rate = 24000 if (self.provider == "voicestudio" and sample_rate == 16000) else sample_rate
        self.speed = speed if speed is not None else get_env_float("TTS_TENCENT_SPEED", default=-0.2)
        self.volume = volume
        self.model_type = model_type
        self.primary_language = primary_language
        self.project_id = project_id
        self.sentence_gap_ms = get_env_int("TTS_TENCENT_SENTENCE_GAP_MS", default=sentence_gap_ms)
        self.poll_interval_seconds = poll_interval_seconds
        self.request_timeout_seconds = request_timeout_seconds
        self._voicestudio_client = None

    def _require_credentials(self):
        if not self.secret_id or not self.secret_key:
            raise ValueError("TTS_TENCENT_SECRET_ID / TTS_TENCENT_SECRET_KEY 未配置，无法调用腾讯云 TTS。")

    def _load_role_voice_map(self) -> dict[str, int]:
        env_mapping = (get_env("TTS_TENCENT_ROLE_VOICE_MAP_JSON", default="") or "").strip()
        role_map = dict(self.DEFAULT_ROLE_VOICE_MAP)
        if not env_mapping:
            return role_map

        try:
            parsed = json.loads(env_mapping)
        except json.JSONDecodeError:
            return role_map

        if not isinstance(parsed, dict):
            return role_map

        for role, voice in parsed.items():
            try:
                role_map[str(role)] = int(voice)
            except (TypeError, ValueError):
                continue
        return role_map

    def _load_voicestudio_role_map(self) -> dict[str, str]:
        raw = (get_env("TTS_VOICESTUDIO_IC_ROLE_MAP_JSON", default="") or "").strip()
        if not raw:
            return {}
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        if not isinstance(parsed, dict):
            return {}
        return {str(k).strip(): str(v).strip() for k, v in parsed.items() if str(k).strip() and str(v).strip()}

    def _get_voicestudio_client(self):
        if self._voicestudio_client is None:
            from content_builder.core.voicestudio_client import VoiceStudioClient
            self._voicestudio_client = VoiceStudioClient()
        return self._voicestudio_client

    def _resolve_voicestudio_profile(self, role: str, voice_type: int) -> str:
        cleaned_role = (role or "").strip()
        if cleaned_role and cleaned_role in self.voicestudio_role_map:
            return self.voicestudio_role_map[cleaned_role]
        from content_builder.core.voicestudio_client import VoiceProfileRegistry
        registry = VoiceProfileRegistry()
        return registry.ic_profile_for_tencent_voice(voice_type).profile_key

    def _sha256_hex(self, value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    def _hmac_sha256(self, key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

    def _sign_headers(self, action: str, payload: dict[str, Any]) -> dict[str, str]:
        self._require_credentials()

        timestamp = int(time.time())
        date = datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime("%Y-%m-%d")
        payload_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

        canonical_headers = f"content-type:application/json; charset=utf-8\nhost:{self.HOST}\n"
        signed_headers = "content-type;host"
        canonical_request = "\n".join([
            "POST",
            "/",
            "",
            canonical_headers,
            signed_headers,
            self._sha256_hex(payload_json),
        ])

        credential_scope = f"{date}/{self.SERVICE}/tc3_request"
        string_to_sign = "\n".join([
            self.ALGORITHM,
            str(timestamp),
            credential_scope,
            self._sha256_hex(canonical_request),
        ])

        secret_date = self._hmac_sha256(("TC3" + self.secret_key).encode("utf-8"), date)
        secret_service = self._hmac_sha256(secret_date, self.SERVICE)
        secret_signing = self._hmac_sha256(secret_service, "tc3_request")
        signature = hmac.new(secret_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

        authorization = (
            f"{self.ALGORITHM} "
            f"Credential={self.secret_id}/{credential_scope}, "
            f"SignedHeaders={signed_headers}, "
            f"Signature={signature}"
        )

        return {
            "Authorization": authorization,
            "Content-Type": "application/json; charset=utf-8",
            "Host": self.HOST,
            "X-TC-Action": action,
            "X-TC-Timestamp": str(timestamp),
            "X-TC-Version": self.VERSION,
        }

    def _post(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        response = requests.post(
            self.ENDPOINT,
            headers=self._sign_headers(action, payload),
            data=json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
            timeout=self.request_timeout_seconds,
        )
        response.raise_for_status()
        data = response.json()
        response_body = data.get("Response", {}) if isinstance(data.get("Response"), dict) else {}
        error = response_body.get("Error", {}) if isinstance(response_body.get("Error"), dict) else {}
        if error:
            code = error.get("Code", "UnknownError")
            message = error.get("Message", "Unknown Tencent TTS error")
            request_id = response_body.get("RequestId", "")
            raise RuntimeError(f"Tencent TTS API error [{code}] {message} | RequestId={request_id}")
        return data

    def _build_dialogue_text(self, dialogues: list, include_speakers: bool = False) -> str:
        lines_out = []
        for block in dialogues:
            if not isinstance(block, dict):
                continue
            lines = block.get("lines", [])
            if not isinstance(lines, list):
                continue
            for line in lines:
                if not isinstance(line, dict):
                    continue
                words = line.get("words", [])
                hanzi = "".join(
                    word.get("cn", "")
                    for word in words
                    if isinstance(word, dict)
                ).strip()
                if not hanzi:
                    continue
                role = (line.get("role") or "").strip()
                line_text = f"{role}：{hanzi}" if include_speakers and role else hanzi
                lines_out.append(line_text)
        return "\n".join(lines_out).strip()

    def _resolve_voice_type(self, role: str) -> int:
        role = (role or "").strip()
        if not role:
            return self.voice_type
        if role not in self.role_voice_map:
            if not hasattr(self, "_unknown_roles"):
                self._unknown_roles = set()
            if role not in self._unknown_roles:
                self._unknown_roles.add(role)
                print(
                    f"  ⚠️  [TTS] 未知角色 '{role}'，使用默认音色 {self.voice_type}。"
                    f" 请将其添加到 DEFAULT_ROLE_VOICE_MAP 或 TTS_TENCENT_ROLE_VOICE_MAP_JSON。"
                )
        return self.role_voice_map.get(role, self.voice_type)

    def _extract_sentence_items(self, lesson_data: dict, include_speakers: bool = False) -> list[dict[str, Any]]:
        course_content = lesson_data.get("course_content", {}) if isinstance(lesson_data.get("course_content"), dict) else {}
        dialogues = course_content.get("dialogues", []) if isinstance(course_content.get("dialogues"), list) else []

        items = []
        global_ref = 1
        for block in dialogues:
            if not isinstance(block, dict):
                continue
            lines = block.get("lines", [])
            if not isinstance(lines, list):
                continue
            for line in lines:
                if not isinstance(line, dict):
                    continue
                role = (line.get("role") or "").strip()
                words = line.get("words", [])
                hanzi = "".join(
                    word.get("cn", "")
                    for word in words
                    if isinstance(word, dict)
                ).strip()
                if not hanzi:
                    global_ref += 1
                    continue
                line_text = f"{role}：{hanzi}" if include_speakers and role else hanzi
                items.append({
                    "line_ref": global_ref,
                    "role": role,
                    "hanzi": hanzi,
                    "source_text": line_text,
                })
                global_ref += 1
        return items

    def build_audio_plan(self, lesson_data: dict, include_speakers: bool = False) -> dict[str, Any]:
        lesson_metadata = lesson_data.get("lesson_metadata", {}) if isinstance(lesson_data.get("lesson_metadata"), dict) else {}
        course_content = lesson_data.get("course_content", {}) if isinstance(lesson_data.get("course_content"), dict) else {}
        dialogues = course_content.get("dialogues", []) if isinstance(course_content.get("dialogues"), list) else []

        dialogue_text = self._build_dialogue_text(dialogues, include_speakers=include_speakers)
        return {
            "audio_plan": {
                "lesson_id": lesson_metadata.get("lesson_id"),
                "course_id": lesson_metadata.get("course_id"),
                "lesson_title": lesson_metadata.get("title", ""),
                "provider": self.provider,
                "mode": "full_dialogue_audio",
                "voice_type": self.voice_type,
                "codec": self.codec,
                "sample_rate": self.sample_rate,
                "source_text": dialogue_text,
                "text_length": len(dialogue_text),
                "include_speakers": include_speakers,
            }
        }

    def _text_to_voice(
        self,
        text: str,
        session_id: str | None = None,
        enable_subtitle: bool = False,
        voice_type: int | None = None,
    ) -> dict[str, Any]:
        payload = {
            "Text": text,
            "SessionId": session_id or f"tts-{uuid.uuid4()}",
            "ProjectId": self.project_id,
            "ModelType": self.model_type,
            "Volume": self.volume,
            "Codec": self.codec,
            "VoiceType": voice_type or self.voice_type,
            "SampleRate": self.sample_rate,
            "PrimaryLanguage": self.primary_language,
            "Speed": self.speed,
            "EnableSubtitle": enable_subtitle,
        }
        response = self._post("TextToVoice", payload)
        return response.get("Response", {}) if isinstance(response.get("Response"), dict) else {}

    def _compose_full_lesson_audio(
        self,
        audio_files: list[Path],
        output_path: Path,
    ) -> Path | None:
        if not audio_files:
            return None

        concat_manifest = output_path.with_suffix(".concat.txt")
        silence_file = output_path.with_suffix(".gap.mp3")

        lines = []

        try:
            if self.sentence_gap_ms > 0 and len(audio_files) > 1:
                silence_duration_seconds = max(self.sentence_gap_ms, 0) / 1000
                subprocess.run(
                    [
                        "ffmpeg",
                        "-y",
                        "-f",
                        "lavfi",
                        "-i",
                        f"anullsrc=r={self.sample_rate}:cl=mono",
                        "-t",
                        f"{silence_duration_seconds:.3f}",
                        "-q:a",
                        "9",
                        "-acodec",
                        "libmp3lame",
                        str(silence_file),
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                )

            for index, file in enumerate(audio_files):
                normalized_path = file.resolve().as_posix().replace("'", "'\\''")
                lines.append(f"file '{normalized_path}'")
                if silence_file.exists() and index < len(audio_files) - 1:
                    silence_path = silence_file.resolve().as_posix().replace("'", "'\\''")
                    lines.append(f"file '{silence_path}'")

            concat_manifest.write_text("\n".join(lines), encoding="utf-8")

            concat_cmd = [
                "ffmpeg",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_manifest),
            ]
            concat_cmd.extend(ffmpeg_mp3_args())
            concat_cmd.append(str(output_path))
            subprocess.run(
                concat_cmd,
                check=True,
                capture_output=True,
                text=True,
            )
            return output_path if output_path.exists() else None
        finally:
            if concat_manifest.exists():
                concat_manifest.unlink()
            if silence_file.exists():
                silence_file.unlink()

    def _probe_audio_duration_seconds(self, audio_file: Path) -> float:
        try:
            result = subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    str(audio_file),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            return max(0.0, float((result.stdout or "").strip() or 0.0))
        except Exception:
            return 0.0

    def submit_full_dialogue_audio(self, lesson_data: dict, include_speakers: bool = False) -> dict[str, Any]:
        plan = self.build_audio_plan(lesson_data, include_speakers=include_speakers)
        audio_plan = plan["audio_plan"]
        text = audio_plan.get("source_text", "")
        if not text:
            raise ValueError("当前 lesson 没有可用于合成的课文原文。")

        payload = {
            "Text": text,
            "ProjectId": self.project_id,
            "ModelType": self.model_type,
            "Volume": self.volume,
            "Codec": self.codec,
            "VoiceType": self.voice_type,
            "SampleRate": self.sample_rate,
            "PrimaryLanguage": self.primary_language,
            "Speed": self.speed,
            "EnableSubtitle": False,
        }
        response = self._post("CreateTtsTask", payload)
        response_data = response.get("Response", {}) if isinstance(response.get("Response"), dict) else {}
        raw_task_data = response_data.get("Data")
        if isinstance(raw_task_data, dict):
            task_id = (raw_task_data.get("TaskId") or "").strip()
        elif isinstance(raw_task_data, str):
            task_id = raw_task_data.strip()
        else:
            task_id = ""

        if not task_id:
            raise RuntimeError(
                "Tencent TTS 提交成功但未返回 task_id，请检查音色、服务开通状态或计费配置。"
            )

        return {
            "audio_render_artifacts": {
                **audio_plan,
                "status": "submitted",
                "task_id": task_id,
                "request_id": response_data.get("RequestId", ""),
                "result_url": "",
                "error_message": "",
            }
        }

    def render_sentence_audio_assets(
        self,
        lesson_data: dict,
        output_dir: str | Path,
        include_speakers: bool = False,
        enable_subtitle: bool = False,
        public_base_url: str = "/media/audio",
    ) -> dict[str, Any]:
        lesson_metadata = lesson_data.get("lesson_metadata", {}) if isinstance(lesson_data.get("lesson_metadata"), dict) else {}
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)

        items = self._extract_sentence_items(lesson_data, include_speakers=include_speakers)
        rendered_items = []
        sentence_audio_files: list[Path] = []
        storage_backend = "local"
        timeline_cursor_seconds = 0.0

        for item in items:
            line_ref = item["line_ref"]
            source_text = item["source_text"]
            role = item.get("role", "")
            voice_type = self._resolve_voice_type(role)
            voice_profile = (
                self._resolve_voicestudio_profile(role, voice_type)
                if self.provider == "voicestudio"
                else ""
            )
            if self.provider == "voicestudio":
                vs_client = self._get_voicestudio_client()
                from content_builder.core.voicestudio_client import tencent_speed_to_speed
                vs_speed = tencent_speed_to_speed(self.speed)
                signature = fingerprint({
                    "provider": "voicestudio",
                    "text": source_text,
                    "voice_profile": voice_profile,
                    "codec": self.codec,
                    "sample_rate": self.sample_rate,
                    "speed": vs_speed,
                    "recipe": vs_client.recipe_metadata(),
                })[:16]
            else:
                signature = fingerprint({"text": source_text, "voice": voice_type, "codec": self.codec,
                    "sample_rate": self.sample_rate, "speed": self.speed, "volume": self.volume,
                    "model": self.model_type, "primary_language": self.primary_language})[:16]
            filename = f"lesson{lesson_metadata.get('lesson_id')}_line{line_ref}_{signature}.{self.codec}"
            audio_file = output_dir / filename
            response = {}
            sentence_duration_seconds = self._probe_audio_duration_seconds(audio_file) if audio_file.is_file() else 0
            if sentence_duration_seconds <= 0:
                if self.provider == "voicestudio":
                    print(f"  [VoiceStudio ZH TTS] line {line_ref} | role={role or 'N/A'} | voice={voice_profile}: {source_text}")
                    temporary = audio_file.with_suffix(".tmp." + self.codec)
                    try:
                        vs_client.synthesize(
                            source_text,
                            temporary,
                            voice=voice_profile,
                            language="zh",
                            speed=vs_speed,
                            response_format=self.codec,
                            sample_rate=DELIVERY_AUDIO_SAMPLE_RATE,
                        )
                        sentence_duration_seconds = self._probe_audio_duration_seconds(temporary)
                        if sentence_duration_seconds <= 0:
                            raise ValueError(f"Unreadable VoiceStudio audio for line {line_ref}")
                        temporary.replace(audio_file)
                    finally:
                        temporary.unlink(missing_ok=True)
                else:
                    print(f"  [Tencent TTS] line {line_ref} | role={role or 'N/A'} | voice={voice_type}: {source_text}")
                    response = self._text_to_voice(text=source_text,
                        session_id=f"lesson-{lesson_metadata.get('lesson_id', 'unknown')}-line-{line_ref}",
                        enable_subtitle=enable_subtitle, voice_type=voice_type)
                    audio_base64 = response.get("Audio", "") if isinstance(response.get("Audio"), str) else ""
                    if not audio_base64:
                        raise RuntimeError(f"Tencent TextToVoice returned no audio for line {line_ref}")
                    temporary = audio_file.with_suffix(".tmp." + self.codec)
                    try:
                        temporary.write_bytes(base64.b64decode(audio_base64, validate=True))
                        if self.codec.lower() == "mp3":
                            ensure_delivery_mp3(temporary)
                        sentence_duration_seconds = self._probe_audio_duration_seconds(temporary)
                        if sentence_duration_seconds <= 0:
                            raise ValueError(f"Unreadable TTS audio for line {line_ref}")
                        temporary.replace(audio_file)
                    finally:
                        temporary.unlink(missing_ok=True)
            sentence_audio_files.append(audio_file)
            start_time_seconds = round(timeline_cursor_seconds, 3)
            end_time_seconds = round(start_time_seconds + sentence_duration_seconds, 3)
            lesson_folder = output_dir.name
            object_key = f"zh/audio/{lesson_folder}/sentences/{filename}"
            audio_url = ""

            rendered_item = {
                "line_ref": line_ref,
                "role": item.get("role", ""),
                "hanzi": item.get("hanzi", ""),
                "source_text": source_text,
                "provider": self.provider,
                "mode": "sentence_audio",
                "voice_type": voice_type,
                "codec": self.codec,
                "sample_rate": self.sample_rate,
                "sentence_gap_ms": self.sentence_gap_ms,
                "duration_seconds": round(sentence_duration_seconds, 3),
                "start_time_seconds": start_time_seconds,
                "end_time_seconds": end_time_seconds,
                "status": "ready",
                "session_id": response.get("SessionId", ""),
                "request_id": response.get("RequestId", ""),
                "audio_url": audio_url,
                "object_key": object_key,
                "local_audio_file": str(audio_file),
                "subtitles": response.get("Subtitles", []) if isinstance(response.get("Subtitles"), list) else [],
            }
            if voice_profile:
                rendered_item["voice_profile"] = voice_profile
            rendered_items.append(rendered_item)
            timeline_cursor_seconds = end_time_seconds
            if self.sentence_gap_ms > 0 and item != items[-1]:
                timeline_cursor_seconds = round(timeline_cursor_seconds + (self.sentence_gap_ms / 1000), 3)

        full_signature = fingerprint({"clips": [file_digest(path) for path in sentence_audio_files], "gap_ms": self.sentence_gap_ms})[:16]
        full_audio_filename = f"lesson{lesson_metadata.get('lesson_id')}_full_dialogue_{full_signature}.{self.codec}"
        full_audio_path = output_dir / full_audio_filename
        full_audio_file = full_audio_path if full_audio_path.is_file() and self._probe_audio_duration_seconds(full_audio_path) > 0 else self._compose_full_lesson_audio(sentence_audio_files, full_audio_path)
        full_audio_payload = {
            "status": "missing",
                "audio_url": "",
                "local_audio_file": "",
                "codec": self.codec,
                "duration_seconds": round(timeline_cursor_seconds, 3),
            }
        if full_audio_file:
            lesson_folder = output_dir.name
            full_audio_duration_seconds = self._probe_audio_duration_seconds(full_audio_file) or timeline_cursor_seconds
            full_audio_payload = {
                "status": "ready",
                "audio_url": "",
                "object_key": f"zh/audio/{lesson_folder}/full/{full_audio_filename}",
                "local_audio_file": str(full_audio_file),
                "codec": self.codec,
                "duration_seconds": round(full_audio_duration_seconds, 3),
            }

        unknown = getattr(self, "_unknown_roles", set())
        if unknown:
            print(f"\n  📋 [TTS] 本课未登记角色汇总（共 {len(unknown)} 个，均使用了默认音色 {self.voice_type}）：")
            for r in sorted(unknown):
                print(f"       - \"{r}\": <voice_id>  ← 请补充到 DEFAULT_ROLE_VOICE_MAP")
            print(f"       也可在 .env 中设置：TTS_TENCENT_ROLE_VOICE_MAP_JSON={{\"角色名\": voice_id, ...}}\n")

        return {
            "lesson_audio_assets": {
                "lesson_id": lesson_metadata.get("lesson_id"),
                "course_id": lesson_metadata.get("course_id"),
                "lesson_title": lesson_metadata.get("title", ""),
                "provider": self.provider,
                "mode": "sentence_audio",
                "default_voice_type": self.voice_type,
                "role_voice_map": self.role_voice_map,
                "codec": self.codec,
                "sample_rate": self.sample_rate,
                "include_speakers": include_speakers,
                "storage_backend": storage_backend,
                "sentence_gap_ms": self.sentence_gap_ms,
                "full_audio": full_audio_payload,
                "items": rendered_items,
            }
        }

    def get_task_status(self, task_id: str) -> dict[str, Any]:
        payload = {"TaskId": task_id}
        response = self._post("DescribeTtsTaskStatus", payload)
        response_data = response.get("Response", {}) if isinstance(response.get("Response"), dict) else {}
        return response_data.get("Data", {}) if isinstance(response_data.get("Data"), dict) else {}

    def wait_for_task(self, task_id: str, timeout_seconds: int = 1800) -> dict[str, Any]:
        started = time.time()
        while True:
            data = self.get_task_status(task_id)
            status = data.get("Status")
            if status == 2:
                return data
            if status == 3:
                return data
            if time.time() - started > timeout_seconds:
                raise TimeoutError(f"Tencent TTS polling timed out after {timeout_seconds} seconds.")
            print(f"    ... task {task_id} 当前状态: {data.get('StatusStr', 'unknown')}")
            time.sleep(self.poll_interval_seconds)

    def download_audio(self, result_url: str, output_path: str | Path) -> Path:
        if not result_url:
            raise ValueError("result_url 为空，无法下载音频。")
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        response = requests.get(result_url, timeout=self.request_timeout_seconds)
        response.raise_for_status()
        output_path.write_bytes(response.content)
        return output_path
