import json
import re
from typing import Any

from content_builder.core.llm_providers import BaseLLMProvider
from content_builder.core.narration_beats import (
    DEFAULT_PAUSE_AFTER_MS,
    compile_beats_to_subtitle,
    estimate_beats_duration,
    has_blocking_lint_errors,
    lint_beats,
    normalize_beats,
)


_HANZI_ONLY_RE = re.compile(r"[\u3400-\u9fff]+")


def _extract_prior_vocab_words(prior_memory: dict | None) -> list[str]:
    if not isinstance(prior_memory, dict):
        return []
    return sorted({str(w).strip() for w in prior_memory.keys() if str(w).strip()})


def _compact_vocab(vocabulary: list, prior_words: set[str]) -> list[dict]:
    items = []
    for v in vocabulary or []:
        if not isinstance(v, dict):
            continue
        word = str(v.get("word") or v.get("term") or "").strip()
        if not word:
            continue
        items.append({
            "word": word,
            "pinyin": str(v.get("pinyin") or "").strip(),
            "meaning": str(v.get("definition") or v.get("translation") or "").strip(),
            "part_of_speech": str(v.get("part_of_speech") or "").strip(),
            "status": "recycled" if word in prior_words else "new",
        })
    return items


def _compact_lines(dialogues: list) -> list[dict]:
    lines = []
    running_ref = 1
    for section in dialogues or []:
        if not isinstance(section, dict):
            continue
        if "chinese" in section:
            hanzi = str(section.get("chinese") or "").strip()
            if hanzi:
                lines.append({
                    "line_ref": int(section.get("line_ref") or running_ref),
                    "role": str(section.get("role") or "").strip(),
                    "hanzi": hanzi,
                    "pinyin": str(section.get("pinyin") or "").strip(),
                    "translation": str(section.get("translation") or section.get("english") or "").strip(),
                })
                running_ref += 1
        elif "lines" in section:
            for line in section.get("lines") or []:
                if not isinstance(line, dict):
                    continue
                words = line.get("words") or []
                hanzi = "".join(t.get("cn", "") for t in words if isinstance(t, dict)).strip()
                pinyin = " ".join(str(t.get("py") or "").strip() for t in words if isinstance(t, dict) and t.get("py")).strip()
                if hanzi:
                    lines.append({
                        "line_ref": int(line.get("line_ref") or running_ref),
                        "role": str(line.get("role") or section.get("role") or "").strip(),
                        "hanzi": hanzi,
                        "pinyin": pinyin,
                        "translation": str(line.get("translation") or line.get("english") or "").strip(),
                    })
                    running_ref += 1
        elif "hanzi" in section:
            hanzi = str(section.get("hanzi") or "").strip()
            if hanzi:
                lines.append({
                    "line_ref": int(section.get("line_ref") or running_ref),
                    "role": str(section.get("role") or "").strip(),
                    "hanzi": hanzi,
                    "pinyin": str(section.get("pinyin") or "").strip(),
                    "translation": str(section.get("translation") or "").strip(),
                })
                running_ref += 1
    return lines


def _compact_materials(teaching_materials: dict | None) -> dict:
    if not isinstance(teaching_materials, dict):
        return {"language_notes": [], "grammar_sections": []}
    return {
        "language_notes": teaching_materials.get("language_notes") or [],
        "grammar_sections": teaching_materials.get("grammar_sections") or [],
    }


def _beat_format_instructions() -> str:
    return """
【VoiceStudio 专属 Beat 化旁白格式（最高优先级）】
每一页的旁白不再写成一个内联 `[zh:...]` 的大段落，而是输出结构化的 `narration_beats` 数组：
- 每个 beat 只有 3 种 `kind`：
  1. `"explain"`：完整、自然的英文讲解句（母语语音合成，0.90x）。
  2. `"target"`：纯净的中文发音示范词/短句（慢速中文教学音色合成，`lang` 固定 `"zh"`，`rate` 取 `"slow"` 或 `"normal"`）。
  3. `"prompt"`：轻量的思考/跟读引导句（如 `"Try saying this line out loud before moving on."`），`pause_after_ms` 默认 `600`–`750`。

【硬性声学规则 — 违反会导致合成音断句生硬】
1. `explain` 与 `prompt` 节拍中**严禁出现**：
   - 任何汉字或 `[zh:...]` 内联标记（想让学生听到中文发音，必须单独拆成一个 `target` beat！）
   - 任何带声调拼音（如 `nǐ hǎo`、`xìng`、`Wáng`、`xiǎojiě`）——拼音只展示在黑板上，旁白永远用 `target` beat 示范读音，或用英文描述声调（如 `"two third tones in a row, so the first rises like a second tone"`）。
   - 圆括号 `()`/`（）`、破折号 `—`/`–`、省略号 `...`（会破坏 TTS 停顿和字幕断句）。
2. `explain` 与 `prompt` 的每一句话**必须是完整独立且语法正确的英文句子**，严禁写出 `"The word here is."` 这种半截话去等后面的 `target` beat。
   - 正确示范：
     - `{"kind": "explain", "text": "Here is how speakers open a polite question about a surname.", "pause_after_ms": 260}`
     - `{"kind": "target", "lang": "zh", "text": "请问，你贵姓？", "rate": "slow", "pause_after_ms": 380}`
     - `{"kind": "explain", "text": "The opening pair translates closely to excuse me, may I ask, and immediately softens your tone.", "pause_after_ms": 260}`
   - 错误示范（严禁）：
     - `{"kind": "explain", "text": "The opening pair is"}` + `{"kind": "target", "text": "请问"}` + `{"kind": "explain", "text": "which means please ask."}`
3. 每页 `target` beat 控制在 **2–5 个**（足以容纳“整句示范 + 1 个核心新词的 2–3 个部件拆读”或“正误对比”，但不要把长句的每个字都剁碎逐一朗读）。
4. **每个 `target` 都必须有“引出语”，严禁结尾孤立复读**：
   - 每个 `target` 前一句 `explain` 或 `prompt` 必须自然引出它（例如介绍整句、拆读某个部件、对比错误形式、或明确邀请跟读）。
   - **严禁**在一页解释完后，无缘无故在结尾再重复读一遍开头已经读过的 `target`（例如 Slide 结尾突然又孤零零念一声 `你好` / `请问` / `你贵姓？`）。
   - 普通页面默认用一句干净、有收束感的 `explain` 结尾。
5. `pause_after_ms` 语义化设置：
   - `explain` → `target` 示范前：`220`–`280` ms
   - 完整句 `target` 后：`340`–`400` ms；单字/部件 `target` 后：`260`–`320` ms
   - `prompt` 思考/跟读提示后：`550`–`700` ms
   - 最后一个 beat：`250`–`320` ms
6. `explain` 单句控制在 **≤ 22 个英文词**，口语自然流畅。
7. **不要**在 `narration` 中手写 `subtitle_en`（程序会自动由 `narration_beats` 编译生成兼容字段）。
"""


def _thorough_classroom_style_block() -> str:
    return """
【讲解风格：细致课堂（Thorough Classroom，实测目标 20–28 秒/页）】
你是一位温和、博学、节奏从容的 1 对 1 中文老师，正在给英文母语者上精讲课：
1. **丰富但克制**：普通对话页/词汇页/用法页目标 **20–28 秒**，语法页 **24–32 秒**，课末总结 **20–28 秒**（只挑 3–4 个最核心的句型，不要罗列全部），极短重复回应句 **10–16 秒**；尽量不超过 **34 秒**。
2. **首现拆词，复现免拆（非常重要！）**：
   - 对本课**首次出现（`status: "new"`）**的高频词、礼貌表达或合成词，**每页挑 1 个最核心的新词，把它的 2–3 个组成字/部件拆开朗读（单字用 `rate: "normal"`）并说明合起来的逻辑**：
     - 例如：`你好` → 拆 `你`（you）+ `好`（good/well）；`请问` → 拆 `请`（please）+ `问`（ask）；`贵姓` → 拆 `贵`（honorable）+ `姓`（surname）；`名字` → 拆 `名` + `字`；`寒假` → 拆 `寒`（cold）+ `假`（vacation）；`飞机票` → 拆 `飞机` + `票`。
   - 对**前课已学（`recycled`）、前几页刚讲过、或纯回应复现句**（如 Slide 2 回敬 `你好`），**不要再重拆单字**，聚焦语气、礼貌对称性或对话功能。
3. **教学增量价值（划清“不要照念黑板”的边界）**：
   - **应该口头带过**：核心新词的「声音 ↔ 构词部件含义」连接（初学者光看黑板小字不够，必须耳朵听到！）。
   - **不要照念**：页面标题、课号、`"focus_text says..."`、或词典里冗长的多义项括号。
   - **同时补充屏幕看不出来的价值**：① 真实语境与社交礼仪/文化背景；② 实用替换小场景；③ 易错点 / 声调变化提醒（用英文自然说明，不要写拼音）。
4. **禁用模板套话**：不要用 `"Let's look at..."`、`"Let's break it down."`、`"Great job! Let's..."`、`"This is a very common and polite way..."`、`"key phrase for..."`、`"We begin with..."`、`"Our final grammar point..."`。每页换一种自然的切入方式（提问、情境引入、对比、衔接上一句剧情等）。
5. **互动钩子保持克制**：
   - `prompt` beat（跟读/思考提示 + 重复示范）**每课只放 3–5 页**（大约每 3–4 页出现 1 次），只用在**核心高频句、易错声调或正误对比页**。
   - **严禁每页结尾都加 `"Try saying..."`**；绝大多数普通页面直接以一句干净、有收束感的 `explain` 结尾即可。
   - 如果这一页确实适合放 `prompt`，每次换不同说法（如 `"Pause for a beat and picture yourself replying."`、`"Read that line softly once."`、`"Notice the rising first syllable as you shadow."`）。
6. **去重纪律**：
   - 严格参考 `teaching_brief` 中的 `recycled_words` 与 `already_explained_summary`。
   - `line_walkthrough` 聚焦“当前对话语境 + 1 个核心新词拆解 + 语气文化”；`grammar_focus` 聚焦“结构规律 + 新例句演示 + 正误对比”，绝不重复念前面讲过的单词定义。

【高质量 Beat Few-Shot 范例】
范例 A（首现核心词 `line_walkthrough`，**整句慢读 → 拆读构词部件 → 组合意象与场景自然收束**，约 20 秒）：
[
  {"kind": "explain", "text": "Picture meeting a new classmate in the hallway for the first time.", "pause_after_ms": 240},
  {"kind": "target", "lang": "zh", "text": "你好！", "rate": "slow", "pause_after_ms": 360},
  {"kind": "explain", "text": "It pairs two everyday words. The first one means you.", "pause_after_ms": 220},
  {"kind": "target", "lang": "zh", "text": "你", "rate": "normal", "pause_after_ms": 280},
  {"kind": "explain", "text": "And the second one means good or well.", "pause_after_ms": 220},
  {"kind": "target", "lang": "zh", "text": "好", "rate": "normal", "pause_after_ms": 320},
  {"kind": "explain", "text": "Put together, you are wishing the other person well, and it works with anyone at any time of day.", "pause_after_ms": 280}
]

范例 B（核心易错 usage_focus，**保留 1 个轻量 prompt**，约 23 秒）：
[
  {"kind": "explain", "text": "When someone asks about your surname respectfully, remember a quick rule about modesty.", "pause_after_ms": 240},
  {"kind": "target", "lang": "zh", "text": "我姓王。", "rate": "slow", "pause_after_ms": 360},
  {"kind": "explain", "text": "Never attach the honorable word to your own family name. To native ears, that sounds boastful.", "pause_after_ms": 240},
  {"kind": "target", "lang": "zh", "text": "我贵姓王。", "rate": "normal", "pause_after_ms": 340},
  {"kind": "prompt", "text": "Say the modest answer once so your ear remembers the contrast.", "pause_after_ms": 600},
  {"kind": "target", "lang": "zh", "text": "我姓王。", "rate": "normal", "pause_after_ms": 280}
]
"""


class Task3ExplanationGenerator:
    FOUNDATION_BATCH_SIZE = 8  # tighter batch size improves continuity & reduces context drift

    def __init__(self, llm_provider: BaseLLMProvider):
        self.llm = llm_provider

    # ── Stage 1: Teaching Brief ───────────────────────────────────────────────

    def _build_teaching_brief_system_prompt(self) -> str:
        return """
You are a curriculum director preparing a compact teaching brief for an Integrated Chinese video lesson aimed at English native speakers (thorough classroom style, 22-30s per slide).
Return ONLY valid JSON (no markdown).

Your job is to prevent repetition across slides and across lessons:
1. List `new_words` (words marked status="new" that truly deserve explanation) and `recycled_words` (words marked status="recycled" that should only be referenced briefly, never re-defined).
2. Create `line_owners`: for each line_ref in the dialogue, specify ONE primary teaching focus (context/tone/culture/single new word) and list anything to defer to grammar_focus so lines stay crisp and never steal grammar thunder.
3. Create `grammar_owners`: for each grammar_section (by grammar_id or title), specify what structural pattern, fresh example, and common error it uniquely owns (no re-defining vocabulary from earlier line slides).
4. Create `cultural_hooks`: 2-5 authentic cultural/pragmatic insights tied to specific line_refs or grammar_ids.
5. Create `glossary`: 5-12 key Chinese/teaching terms with a single consistent English label (used later for multilingual localization consistency).

Output JSON schema:
{
  "lesson_arc": "1-2 sentences describing the communicative storyline",
  "new_words": ["词1", "词2"],
  "recycled_words": ["旧词1"],
  "line_owners": [
    {"line_ref": 1, "focus": "...", "defer_to_grammar": ["..."]}
  ],
  "grammar_owners": [
    {"id": "G-1", "unique_angle": "...", "fresh_example_zh": "..."}
  ],
  "cultural_hooks": [
    {"ref": "line 3", "insight": "..."}
  ],
  "glossary": [
    {"zh": "请问", "en_label": "polite opener"}
  ]
}
""".strip()

    def _build_teaching_brief_prompt(
        self,
        metadata: dict,
        lines: list[dict],
        materials: dict,
        vocab_items: list[dict],
        grammar_points: list,
    ) -> str:
        payload = {
            "lesson_title": metadata.get("title", ""),
            "lesson_id": metadata.get("lesson_id"),
            "lines": lines,
            "vocabulary": vocab_items,
            "language_notes": materials.get("language_notes") or [],
            "grammar_sections": materials.get("grammar_sections") or [],
            "extra_grammar": grammar_points or [],
        }
        return f"Lesson Data:\n{json.dumps(payload, ensure_ascii=False)}"

    def generate_teaching_brief(
        self,
        metadata: dict,
        lines: list[dict],
        materials: dict,
        vocab_items: list[dict],
        grammar_points: list,
    ) -> dict:
        system_prompt = self._build_teaching_brief_system_prompt()
        prompt = self._build_teaching_brief_prompt(metadata, lines, materials, vocab_items, grammar_points)
        try:
            result = self.llm.generate_structured_json(
                prompt,
                file_path=None,
                file_obj=None,
                system_prompt=system_prompt,
            )
            if isinstance(result, dict):
                return result
        except Exception as exc:
            print(f"  ⚠️ Teaching Brief 生成失败，回退为精简默认规划: {exc}")
        return {
            "lesson_arc": "",
            "new_words": [v["word"] for v in vocab_items if v.get("status") == "new"],
            "recycled_words": [v["word"] for v in vocab_items if v.get("status") == "recycled"],
            "line_owners": [],
            "grammar_owners": [],
            "cultural_hooks": [],
            "glossary": [],
        }

    # ── Stage 2: Full Lesson Writer Prompt ────────────────────────────────────

    def _build_full_writer_system_prompt(self) -> str:
        return f"""
你是一位专业的中文教学视频老师。请根据课程内容生成结构清晰、适合模板卡片展示与 VoiceStudio 分节拍配音合成的【教学讲解脚本】。
只输出合法 JSON，不要包含任何 Markdown。

{_thorough_classroom_style_block()}

{_beat_format_instructions()}

【字段与模板规范】
1. `segment_type` 可选值：`"line_walkthrough"`, `"vocabulary_focus"`, `"grammar_focus"`, `"usage_focus"`, `"recap"`。
2. `template_name` 映射：
   - `line_walkthrough` → `"line_focus"`
   - `vocabulary_focus` → `"vocab_spotlight"`
   - `grammar_focus` → `"grammar_pattern"`（枚举/规律表用 `"grammar_table"` 并输出 `visual_blocks`）
   - `usage_focus` → `"usage_note"`
   - `recap` → `"lesson_recap"`
3. 每条 Language Note 必须融入实际讲解，并填写 `source_note_ids`（如 `["LN-1"]`）。
4. `visual_notes` 只给制作人员看，不会显示在课件上；给学生的简短提示填在 `on_screen_text.notes`。
5. `on_screen_text.main_title` 固定为本课标题；`focus_text` 只写汉字和标点（不含内嵌拼音），拼音放 `focus_pinyin`。
6. `highlight_words` 每项统一使用 `word`、`pinyin`、`translation`、`explanation_en`、`character_insight_en`。
7. `grammar_table` 的 `char_grid.items` 每项统一使用 `char`、`pinyin`、`translation`。
8. 问答例句统一使用 `"Q: 问句 A: 答句"` 格式；槽位备选词用方括号 `[这/那]`，不要用裸 `/`。
9. `usage_focus` 的 `on_screen_text.notes` 使用 `"Correct: 正确例句。 Incorrect: 错误例句。"` 格式，且 `highlight_words` 必填 2–4 词。
10. `grammar_focus` 每页最多 4 条 `grammar_points`，超出拆分。
11. `estimated_duration_seconds` 只是参考值，程序会根据 `narration_beats` 自动重算准确时长。

【输出结构】
{{
  "global_config": {{
    "teaching_style": "thorough_classroom",
    "target_audience": "English native speakers learning Chinese",
    "presenter_mode": "voice_over",
    "visual_style": "blackboard_slide_deck",
    "lesson_main_title": "本课课文标题"
  }},
  "segments": [
    {{
      "segment_id": 1,
      "segment_type": "line_walkthrough",
      "template_name": "line_focus",
      "source_line_refs": [1],
      "source_grammar_ids": [],
      "source_note_ids": ["LN-1"],
      "segment_title": "片段标题",
      "teaching_goal": "这一页的核心教学目标",
      "narration_beats": [
        {{"kind": "explain", "text": "Complete natural English sentence with no Hanzi or pinyin.", "pause_after_ms": 260}},
        {{"kind": "target", "lang": "zh", "text": "你好！", "rate": "slow", "pause_after_ms": 380}}
      ],
      "on_screen_text": {{
        "main_title": "本课课文标题",
        "focus_text": "你好！",
        "focus_pinyin": "Nǐ hǎo!",
        "focus_gloss_en": "Hello!",
        "notes": "给学生看的简短提示"
      }},
      "highlight_words": [
        {{
          "word": "你好",
          "pinyin": "nǐ hǎo",
          "translation": "hello",
          "explanation_en": "Standard everyday greeting.",
          "character_insight_en": "Literally 'you' + 'good'."
        }}
      ],
      "grammar_points": [],
      "visual_notes": "内部制作备注",
      "estimated_duration_seconds": 24
    }}
  ]
}}
""".strip()

    def _build_prompt(
        self,
        metadata: dict,
        dialogues: list,
        teaching_materials: dict,
        vocab_items: list[dict],
        grammar: list,
        batch_mode: str,
        teaching_brief: dict,
        already_explained: list[str],
    ) -> str:
        lesson_context = {
            "metadata": metadata,
            "teaching_materials": teaching_materials,
            "vocabulary": vocab_items,  # Full lesson vocabulary (no [:12] truncation)
            "grammar_points": grammar,  # Full grammar list (no [:8] truncation)
            "teaching_brief": teaching_brief,
        }
        lesson_context_str = json.dumps(lesson_context, ensure_ascii=False)
        batch_state_str = json.dumps(
            {
                "batch_mode": batch_mode,
                "already_explained_summary": already_explained[-16:],
                "dialogues": dialogues,
            },
            ensure_ascii=False,
        )

        if batch_mode == "foundation":
            line_refs = [d["line_ref"] for d in dialogues if isinstance(d, dict) and "line_ref" in d]
            n_lines = len(line_refs)
            ref_str = str(line_refs) if line_refs else "（见 dialogues 数据）"
            batch_guidance = f"""
【本轮生成目标：逐句讲解阶段（共 {n_lines} 行）】
- 【强制覆盖】本批次必须覆盖的课文行编号为：{ref_str}。每一行都必须有至少 1 个 `line_walkthrough` segment，一行都不能少。
- 严格按课文对话顺序讲解，允许穿插 `vocabulary_focus` 或 `usage_focus`，但严禁生成 `grammar_focus` 或 `recap`。
- 【一句一页原则】每个 `line_walkthrough` 的 `source_line_refs` 只能包含 1 个 line_ref。
- 遇到超过 40 个汉字的超长原句，请按自然停顿拆成多个独立 `line_walkthrough` segment，每页有独立 `narration_beats`。
- 对极短重复句（如回敬“你好”），用 12–18 秒简短说明其回应功能即可。
- 参考 `already_explained_summary`，**绝对不要重复拆解前面批次已经讲过的词义**。
"""
        else:
            batch_guidance = """
【本轮生成目标：语法讲解 + 课末总结阶段】
- 本轮不再重复逐句讲解对话。
- 必须覆盖 `teaching_materials.grammar_sections` 中的每一个语法点，按教材顺序展开，并填好 `source_grammar_ids`。
- 每个语法页严格聚焦 `teaching_brief.grammar_owners` 给定的独特角度：结构规律 + **新场景例句** + 常见错误对比；不要把前面对话页讲过的词义从头背诵一遍。
- 数字、日期、时间等枚举/规律表语法，优先使用 `template_name: "grammar_table"`。
- 如果本课 `grammar_sections` 为空，可直接围绕本课高频句型/核心表达做 1–2 个实用扩展总结或直接进入 `recap`。
- 最后必须包含 1 个 `recap` segment，`highlight_words` 列出 4–6 个最值得回顾的核心句型/词汇（统一使用 `word`/`pinyin`/`translation` 字段）。
"""

        return f"""
课程静态上下文（整课共享）：
{lesson_context_str}

本批次状态与对话数据：
{batch_state_str}

{batch_guidance}
""".strip()

    # ── Stage 3: Targeted Beat Repair ─────────────────────────────────────────

    def _build_repair_system_prompt(self) -> str:
        return """
You are a VoiceStudio TTS script editor. Fix the lint issues in this single slide's `narration_beats` while preserving its warm, thorough classroom tone (22-30s target, rich real-life context/cultural value, zero repetition).
Return ONLY valid JSON: {"narration_beats": [...]}

Strict rules:
- `explain` / `prompt` beats: COMPLETE natural English sentences ONLY. ZERO Chinese characters, ZERO `[zh:...]`, ZERO tone-marked pinyin, ZERO parentheses, ZERO em-dashes, ZERO ellipses.
- `target` beats: 纯净中文汉字/标点 only, `lang: "zh"`, `rate: "slow"` or `"normal"`.
- Target 2-5 `target` beats and total estimated duration 18-34s (short replies 12-18s).
""".strip()

    def _repair_segment_beats(self, segment: dict, findings: list[dict], brief: dict) -> list[dict] | None:
        issue_lines = [f"- beat[{f.get('beat_index', 'seg')}] {f['code']}: {f['message']}" for f in findings]
        on_screen = segment.get("on_screen_text") or {}
        system_prompt = self._build_repair_system_prompt()
        prompt = f"""
Slide context:
- segment_type: {segment.get('segment_type')}
- segment_title: {segment.get('segment_title')}
- focus_text: {on_screen.get('focus_text', '')}
- focus_gloss_en: {on_screen.get('focus_gloss_en', '')}
- glossary: {json.dumps(brief.get('glossary', [])[:10], ensure_ascii=False)}

Current beats:
{json.dumps(segment.get('narration_beats') or [], ensure_ascii=False)}

Lint issues to fix:
{chr(10).join(issue_lines)}
""".strip()
        try:
            result = self.llm.generate_structured_json(
                prompt,
                file_path=None,
                file_obj=None,
                system_prompt=system_prompt,
            )
            if isinstance(result, dict) and isinstance(result.get("narration_beats"), list):
                repaired = normalize_beats(result["narration_beats"], default_target_lang="zh")
                if repaired:
                    return repaired
        except Exception as exc:
            print(f"  ⚠️ Beat 修复失败 ({segment.get('segment_title')}): {exc}")
        return None

    # ── Existing-Lesson Beat Rewriter (for A/B pilot & migration) ─────────────

    def _build_rewrite_system_prompt(self) -> str:
        return f"""
You are upgrading the spoken narration of an existing Integrated Chinese slide deck into VoiceStudio-native `narration_beats`.
Do NOT change slide IDs, titles, or visual content. Output ONLY valid JSON (no markdown).

{_thorough_classroom_style_block()}

{_beat_format_instructions()}

Special note on `legacy_narration_for_facts_only`:
- Use it only as a factual cross-check (e.g., if a slide covers a specific language note). Do NOT copy its stiff phrasing, mid-clause `[zh:...]` tags, pinyin, or redundant definitions.
- For a very short reply line (e.g., replying `你好` with `你好`), keep it warm and tight at 10-16s with NO prompt beat and DO NOT re-split already taught words.
- For normal lines/vocab/usage introducing a key NEW word or compound, target 20-28s (usually 5-7 beats: full line slow, unpack 1 key word into 2-3 character/morpheme `target` beats at normal rate, then explain how they combine and close with a warm `explain` sentence).
- For grammar patterns/tables, target 24-32s (usually 5-8 beats total, 2-4 introduced target beats).
- For recap, target 20-28s (highlight 3-4 core patterns cleanly, no prompt beat).
- STRICT RULE: Every `target` beat must be introduced by the preceding `explain`/`prompt` beat; NEVER end a slide with an unintroduced orphan repeat!
- SAME-BATCH ANTI-DUPLICATION: If two consecutive slides in this batch focus on the same word (e.g., a dialogue line and its follow-up vocabulary card), unpack that word's characters only on the FIRST slide; on the second slide focus on usage, collocations, or examples instead.
- STRICT PROMPT BUDGET: follow the per-batch prompt beat limit specified in the user message (at most 1 slide per batch, or 2 only when the batch has 6 key slides; 0 is fine on lighter batches). Vary wording if used; never spam `"Try saying..."` across consecutive slides!
- IMPORTANT: Never put raw Chinese characters or tone-marked pinyin inside `explain` or `prompt` beats!

Output JSON schema:
{{
  "slides": [
    {{
      "segment_id": 1,
      "explained_summary": "1 short line noting the exact new concept taught on this slide (for anti-repetition)",
      "narration_beats": [
        {{"kind": "explain", "text": "...", "pause_after_ms": 260}},
        {{"kind": "target", "lang": "zh", "text": "...", "rate": "slow", "pause_after_ms": 380}}
      ]
    }}
  ]
}}
""".strip()

    def rewrite_existing_segments(
        self,
        lesson_data: dict,
        *,
        prior_memory: dict | None = None,
        batch_size: int = 6,
    ) -> dict:
        """Rewrite narration ONLY for an existing lesson JSON's rendered segments.

        Keeps every slide's visual layout, template_name, source refs, highlight_words,
        and grammar_points intact so old vs new narration & VoiceStudio audio can be
        compared apples-to-apples without re-rendering slide images.
        """
        metadata = lesson_data.get("lesson_metadata") or {}
        course_content = lesson_data.get("course_content") or {}
        teaching_materials = _compact_materials(lesson_data.get("teaching_materials"))
        raw_dialogues = course_content.get("dialogues") or []
        lines = _compact_lines(raw_dialogues)
        prior_words = set(_extract_prior_vocab_words(prior_memory))
        vocab_items = _compact_vocab(course_content.get("vocabulary") or [], prior_words)
        plan = ((lesson_data.get("video_render_plan") or {}).get("explanation") or {})
        segments = [s for s in plan.get("segments") or [] if isinstance(s, dict)]

        print(f"  ▶️ [Brief] 生成 lesson{metadata.get('lesson_id')} 教学大纲与去重规划...")
        brief = self.generate_teaching_brief(metadata, lines, teaching_materials, vocab_items, [])

        def _slide_card_summary(seg: dict) -> dict:
            focus_text = ""
            focus_pinyin = ""
            focus_gloss = ""
            notes = ""
            table_preview = None
            for b in seg.get("visual_blocks") or []:
                if not isinstance(b, dict):
                    continue
                c = b.get("content") or {}
                btype = b.get("block_type")
                if btype in {"hero_line", "pattern_hero", "usage_context", "vocab_grid", "recap_summary"}:
                    focus_text = focus_text or str(c.get("focus_text") or "")
                    focus_pinyin = focus_pinyin or str(c.get("focus_pinyin") or "")
                    focus_gloss = focus_gloss or str(c.get("focus_gloss_en") or "")
                if btype in {"teaching_points", "micro_note", "pattern_breakdown", "usage_context", "recap_summary"}:
                    notes = notes or str(c.get("notes") or "")
                if btype in {"char_grid", "pattern_table"}:
                    table_preview = c
            old_text = ((seg.get("narration_track") or {}).get("subtitle_en") or "").strip()
            return {
                "segment_id": seg.get("segment_id"),
                "segment_type": seg.get("segment_type"),
                "template_name": seg.get("template_name"),
                "segment_title": seg.get("segment_title"),
                "teaching_goal": seg.get("teaching_goal"),
                "source_line_refs": seg.get("source_line_refs") or [],
                "source_grammar_ids": seg.get("source_grammar_ids") or [],
                "source_note_ids": seg.get("source_note_ids") or [],
                "on_screen": {
                    "focus_text": focus_text,
                    "focus_pinyin": focus_pinyin,
                    "focus_gloss_en": focus_gloss,
                    "notes": notes,
                    **({"table": table_preview} if table_preview else {}),
                },
                "highlight_words": [
                    {
                        "word": w.get("word", ""),
                        "pinyin": w.get("pinyin", ""),
                        "translation": w.get("translation", ""),
                    }
                    for w in (seg.get("highlight_words") or [])[:6]
                    if isinstance(w, dict)
                ],
                "grammar_points": [
                    {
                        "pattern": g.get("pattern", ""),
                        "explanation_en": g.get("explanation_en", ""),
                    }
                    for g in (seg.get("grammar_points") or [])[:4]
                    if isinstance(g, dict)
                ],
                "legacy_narration_for_facts_only": old_text,
            }

        summaries = [_slide_card_summary(seg) for seg in segments]
        rewritten_by_id: dict[int, list[dict]] = {}
        already_explained: list[str] = []

        rewrite_system_prompt = self._build_rewrite_system_prompt()
        lesson_prefix = (
            f"Lesson: {metadata.get('title', '')} (lesson_id={metadata.get('lesson_id')})\n"
            "Teaching Brief (single-owner & anti-repetition guide):\n"
            f"{json.dumps(brief, ensure_ascii=False)}"
        )

        total_batches = (len(summaries) + batch_size - 1) // batch_size
        for bi in range(total_batches):
            batch = summaries[bi * batch_size : (bi + 1) * batch_size]
            print(f"  ▶️ [Beats] 重写批次 {bi + 1}/{total_batches}（segments {batch[0]['segment_id']}–{batch[-1]['segment_id']}）...")
            prompt = (
                f"{lesson_prefix}\n\n"
                "Already explained in earlier slides (DO NOT re-define these words/concepts from scratch!):\n"
                f"{json.dumps(already_explained[-20:], ensure_ascii=False)}\n\n"
                f"Slides to rewrite in this batch (count={len(batch)}; prompt beat budget: AT MOST 1 slide, or 2 only if all 6 are key slides; 0 is fine on lighter batches):\n"
                f"{json.dumps(batch, ensure_ascii=False)}"
            )
            result = self.llm.generate_structured_json(
                prompt,
                file_path=None,
                file_obj=None,
                system_prompt=rewrite_system_prompt,
            )
            items = result.get("slides") if isinstance(result, dict) else []
            for item in items or []:
                if not isinstance(item, dict):
                    continue
                sid = item.get("segment_id")
                beats = normalize_beats(item.get("narration_beats"), default_target_lang="zh")
                if sid is not None and beats:
                    rewritten_by_id[int(sid)] = beats
                note = str(item.get("explained_summary") or "").strip()
                if note:
                    already_explained.append(f"seg {sid}: {note}")

        # Stage 3: lint & targeted repair for blocking errors or severely over-long slides
        lint_report = []
        repaired_count = 0
        for seg in segments:
            sid = int(seg.get("segment_id"))
            beats = rewritten_by_id.get(sid)
            if not beats:
                continue
            focus_text = ""
            for b in seg.get("visual_blocks") or []:
                if isinstance(b, dict) and b.get("block_type") == "hero_line":
                    focus_text = str((b.get("content") or {}).get("focus_text") or "")
            is_short = seg.get("segment_type") == "line_walkthrough" and len(_HANZI_ONLY_RE.findall(focus_text)) <= 4
            findings = lint_beats(
                beats,
                base_lang="en",
                target_lang="zh",
                segment_type=str(seg.get("segment_type") or "line_walkthrough"),
                is_short_reply=is_short,
            )
            needs_repair = has_blocking_lint_errors(findings) or any(f["code"] == "too_long" for f in findings)
            if needs_repair:
                print(f"  🔧 [Repair] seg {sid} ({seg.get('segment_title')}) 检测到 {[f['code'] for f in findings]}，正在局部修复...")
                candidate_dict = {
                    "segment_type": seg.get("segment_type"),
                    "segment_title": seg.get("segment_title"),
                    "narration_beats": beats,
                    "on_screen_text": {"focus_text": focus_text, "focus_gloss_en": ""},
                }
                fixed = self._repair_segment_beats(candidate_dict, findings, brief)
                if fixed:
                    fixed_findings = lint_beats(
                        fixed,
                        base_lang="en",
                        target_lang="zh",
                        segment_type=str(seg.get("segment_type") or "line_walkthrough"),
                        is_short_reply=is_short,
                    )
                    if not has_blocking_lint_errors(fixed_findings) or len(fixed_findings) < len(findings):
                        beats = fixed
                        findings = fixed_findings
                        rewritten_by_id[sid] = beats
                        repaired_count += 1
            lint_report.append({
                "segment_id": sid,
                "segment_title": seg.get("segment_title"),
                "estimated_seconds": estimate_beats_duration(beats, base_lang="en"),
                "beat_count": len(beats),
                "target_count": sum(1 for b in beats if b.get("kind") == "target"),
                "issues": findings,
            })

        return {
            "teaching_brief": brief,
            "rewritten_by_id": rewritten_by_id,
            "repaired_count": repaired_count,
            "lint_report": lint_report,
        }

    # ── Helpers for legacy/full run ───────────────────────────────────────────

    def _flatten_dialogue_lines(self, dialogues: list) -> list:
        return _compact_lines(dialogues)

    def _build_missing_line_segment(self, line_item: dict, segment_id: int, lesson_title: str) -> dict:
        hanzi = (line_item.get("hanzi") or "").strip()
        english = (line_item.get("translation") or "").strip()
        pinyin = (line_item.get("pinyin") or "").strip()
        line_ref = line_item.get("line_ref")

        is_short_reply = len(hanzi) <= 4
        lead = (
            "This brief line serves as a natural, polite reply in everyday conversation."
            if is_short_reply
            else "Listen carefully to how this line moves the conversation forward naturally."
        )
        beats = normalize_beats([
            {"kind": "explain", "text": lead, "pause_after_ms": 260},
            *([{"kind": "target", "lang": "zh", "text": hanzi, "rate": "slow", "pause_after_ms": 380}] if hanzi else []),
            *([{"kind": "explain", "text": f"In this context, it means {english}.", "pause_after_ms": 260}] if english else []),
        ])
        subtitle_en = compile_beats_to_subtitle(beats, target_lang="zh", tagged=True)

        return {
            "segment_id": segment_id,
            "segment_type": "line_walkthrough",
            "template_name": "line_focus",
            "source_line_refs": [line_ref] if line_ref else [],
            "source_grammar_ids": [],
            "source_note_ids": [],
            "segment_title": f"Quick Walkthrough: {hanzi}" if hanzi else "Quick Walkthrough",
            "teaching_goal": "Make sure this dialogue line is explicitly covered in the lesson explanation.",
            "narration_beats": beats,
            "narration": {
                "subtitle_en": subtitle_en,
                "beats": beats,
            },
            "on_screen_text": {
                "main_title": lesson_title,
                "focus_text": hanzi,
                "focus_pinyin": pinyin,
                "focus_gloss_en": english,
                "notes": "Quick coverage for a short or lightly emphasized line.",
            },
            "highlight_words": [],
            "grammar_points": [],
            "visual_notes": "Keep this segment brief and visually simple.",
            "estimated_duration_seconds": estimate_beats_duration(beats, base_lang="en") or 10.0,
        }

    def _request_batch(
        self,
        metadata: dict,
        dialogues: list,
        teaching_materials: dict,
        vocab_items: list[dict],
        grammar: list,
        batch_mode: str,
        teaching_brief: dict,
        already_explained: list[str],
    ) -> dict:
        system_prompt = self._build_full_writer_system_prompt()
        prompt = self._build_prompt(
            metadata=metadata,
            dialogues=dialogues,
            teaching_materials=teaching_materials,
            vocab_items=vocab_items,
            grammar=grammar,
            batch_mode=batch_mode,
            teaching_brief=teaching_brief,
            already_explained=already_explained,
        )
        result = self.llm.generate_structured_json(
            prompt,
            file_path=None,
            file_obj=None,
            system_prompt=system_prompt,
        )
        return result if isinstance(result, dict) else {"global_config": {}, "segments": []}

    def _normalize_segment(self, segment: dict, fallback_id: int, lesson_title: str, brief: dict | None = None) -> dict:
        if not isinstance(segment, dict):
            segment = {}

        narration = segment.get("narration") if isinstance(segment.get("narration"), dict) else {}
        on_screen_text = segment.get("on_screen_text") if isinstance(segment.get("on_screen_text"), dict) else {}
        highlight_words = segment.get("highlight_words", []) if isinstance(segment.get("highlight_words"), list) else []
        normalized_highlights = []
        for item in highlight_words:
            if not isinstance(item, dict):
                continue
            normalized_highlights.append({
                "word": (item.get("word") or "").strip(),
                "pinyin": (item.get("pinyin") or "").strip(),
                "translation": (item.get("translation") or item.get("english") or "").strip(),
                "explanation_en": (item.get("explanation_en") or "").strip(),
                "character_insight_en": (item.get("character_insight_en") or "").strip(),
            })

        raw_beats = segment.get("narration_beats") or narration.get("beats") or []
        beats = normalize_beats(raw_beats, default_target_lang="zh")
        seg_type = (segment.get("segment_type") or "line_walkthrough").strip() or "line_walkthrough"
        focus_text = ((on_screen_text.get("focus_text") or on_screen_text.get("focus_hanzi")) or "").strip()

        if beats:
            is_short = seg_type == "line_walkthrough" and len(_HANZI_ONLY_RE.findall(focus_text)) <= 4
            findings = lint_beats(beats, base_lang="en", target_lang="zh", segment_type=seg_type, is_short_reply=is_short)
            if has_blocking_lint_errors(findings) and brief is not None:
                fixed = self._repair_segment_beats({**segment, "narration_beats": beats}, findings, brief)
                if fixed:
                    beats = fixed
            subtitle_en = compile_beats_to_subtitle(beats, target_lang="zh", tagged=True)
            est_duration = estimate_beats_duration(beats, base_lang="en")
        else:
            subtitle_en = ((narration.get("subtitle_en") or narration.get("en")) or "").strip()
            est_duration = segment.get("estimated_duration_seconds", 22)

        result: dict[str, Any] = {
            "segment_id": segment.get("segment_id", fallback_id),
            "segment_type": seg_type,
            "source_line_refs": segment.get("source_line_refs", []) if isinstance(segment.get("source_line_refs"), list) else [],
            "source_grammar_ids": segment.get("source_grammar_ids", []) if isinstance(segment.get("source_grammar_ids"), list) else [],
            "source_note_ids": segment.get("source_note_ids", []) if isinstance(segment.get("source_note_ids"), list) else [],
            "segment_title": (segment.get("segment_title") or "").strip(),
            "teaching_goal": (segment.get("teaching_goal") or "").strip(),
            "narration": {
                "subtitle_en": subtitle_en,
                **({"beats": beats} if beats else {}),
            },
            **({"narration_beats": beats} if beats else {}),
            "on_screen_text": {
                "main_title": (on_screen_text.get("main_title") or lesson_title).strip() or lesson_title,
                "focus_text": focus_text,
                "focus_pinyin": (on_screen_text.get("focus_pinyin") or "").strip(),
                "focus_gloss_en": ((on_screen_text.get("focus_gloss_en") or on_screen_text.get("focus_english")) or "").strip(),
                "notes": (on_screen_text.get("notes") or "").strip(),
            },
            "highlight_words": normalized_highlights,
            "grammar_points": segment.get("grammar_points", []) if isinstance(segment.get("grammar_points"), list) else [],
            "visual_notes": (segment.get("visual_notes") or "").strip(),
            "estimated_duration_seconds": est_duration,
        }
        if (segment.get("template_name") or "").strip() == "grammar_table":
            result["template_name"] = "grammar_table"
            raw_vb = segment.get("visual_blocks")
            if isinstance(raw_vb, list):
                result["visual_blocks"] = raw_vb
        return result

    def run(
        self,
        metadata: dict,
        dialogues: list,
        teaching_materials: dict = None,
        vocabulary: list = None,
        grammar: list = None,
        prior_memory: dict | None = None,
    ):
        print("  ▶️ [Task 3B] 正在生成课文教学讲解脚本（Teaching Brief + narration_beats）...")

        teaching_materials = _compact_materials(teaching_materials)
        vocabulary = vocabulary if vocabulary else []
        grammar = grammar if grammar else []
        prior_words = set(_extract_prior_vocab_words(prior_memory))
        vocab_items = _compact_vocab(vocabulary, prior_words)

        flattened_lines = self._flatten_dialogue_lines(dialogues or [])
        lesson_title = metadata.get("title", "") if isinstance(metadata, dict) else ""

        # Stage 1: Lesson Teaching Brief
        teaching_brief = self.generate_teaching_brief(
            metadata=metadata if isinstance(metadata, dict) else {},
            lines=flattened_lines,
            materials=teaching_materials,
            vocab_items=vocab_items,
            grammar_points=grammar,
        )

        # Stage 2A: Foundation pass (rolling anti-repetition summary across batches)
        foundation_segments: list[dict] = []
        foundation_global: dict = {}
        already_explained: list[str] = []
        n_lines = len(flattened_lines)

        if n_lines > self.FOUNDATION_BATCH_SIZE:
            n_batches = (n_lines + self.FOUNDATION_BATCH_SIZE - 1) // self.FOUNDATION_BATCH_SIZE
            print(f"  ▶️ 检测到 {n_lines} 行对话，分 {n_batches} 批进行 foundation 讲解生成...")
            for i in range(n_batches):
                batch = flattened_lines[i * self.FOUNDATION_BATCH_SIZE : (i + 1) * self.FOUNDATION_BATCH_SIZE]
                print(f"  ▶️ Foundation 批次 {i + 1}/{n_batches}（行 {batch[0]['line_ref']}–{batch[-1]['line_ref']}）...")
                result = self._request_batch(
                    metadata=metadata,
                    dialogues=batch,
                    teaching_materials=teaching_materials,
                    vocab_items=vocab_items,
                    grammar=grammar,
                    batch_mode="foundation",
                    teaching_brief=teaching_brief,
                    already_explained=already_explained,
                )
                batch_segs = result.get("segments", []) if isinstance(result.get("segments"), list) else []
                foundation_segments.extend(batch_segs)
                for s in batch_segs:
                    if isinstance(s, dict):
                        title = str(s.get("segment_title") or "").strip()
                        goal = str(s.get("teaching_goal") or "").strip()
                        if title or goal:
                            already_explained.append(f"{title}: {goal}".strip(": "))
                if not foundation_global:
                    foundation_global = result.get("global_config", {}) or {}
        else:
            result = self._request_batch(
                metadata=metadata,
                dialogues=flattened_lines or (dialogues or []),
                teaching_materials=teaching_materials,
                vocab_items=vocab_items,
                grammar=grammar,
                batch_mode="foundation",
                teaching_brief=teaching_brief,
                already_explained=already_explained,
            )
            foundation_segments = result.get("segments", []) if isinstance(result.get("segments"), list) else []
            for s in foundation_segments:
                if isinstance(s, dict):
                    title = str(s.get("segment_title") or "").strip()
                    goal = str(s.get("teaching_goal") or "").strip()
                    if title or goal:
                        already_explained.append(f"{title}: {goal}".strip(": "))
            foundation_global = result.get("global_config", {}) or {}

        # Stage 2B: Advanced pass (receives full dialogue + already_explained from foundation!)
        advanced_result = self._request_batch(
            metadata=metadata,
            dialogues=flattened_lines or (dialogues or []),
            teaching_materials=teaching_materials,
            vocab_items=vocab_items,
            grammar=grammar,
            batch_mode="advanced",
            teaching_brief=teaching_brief,
            already_explained=already_explained,
        )
        advanced_global = advanced_result.get("global_config", {}) if isinstance(advanced_result.get("global_config"), dict) else {}

        merged_segments: list[dict] = []
        merged_segments.extend(foundation_segments)
        merged_segments.extend(advanced_result.get("segments", []) if isinstance(advanced_result.get("segments"), list) else [])

        all_line_refs = [item["line_ref"] for item in flattened_lines if item.get("line_ref")]
        WALKTHROUGH_TYPES = {"line_walkthrough", "usage_focus"}
        covered_line_refs = set()
        for segment in merged_segments:
            if not isinstance(segment, dict):
                continue
            if segment.get("segment_type") not in WALKTHROUGH_TYPES:
                continue
            refs = segment.get("source_line_refs", [])
            if isinstance(refs, list):
                for ref in refs:
                    if isinstance(ref, int):
                        covered_line_refs.add(ref)

        missing_line_refs = [ref for ref in all_line_refs if ref not in covered_line_refs]
        if missing_line_refs:
            print(f"  ⚠️ Task 3B 检测到未覆盖课文行 {missing_line_refs}，正在自动补全讲解片段...")
            line_lookup = {item["line_ref"]: item for item in flattened_lines}
            fallback_segments = [
                self._build_missing_line_segment(line_lookup[ref], 0, lesson_title)
                for ref in missing_line_refs
                if ref in line_lookup
            ]
            for fallback in sorted(fallback_segments, key=lambda s: (s.get("source_line_refs") or [0])[0]):
                fallback_ref = (fallback.get("source_line_refs") or [0])[0]
                insert_idx = next(
                    (i for i, seg in enumerate(merged_segments)
                     if isinstance(seg, dict)
                     and isinstance(seg.get("source_line_refs"), list)
                     and fallback_ref in seg["source_line_refs"]),
                    None,
                )
                if insert_idx is None:
                    insert_idx = next(
                        (i for i, s in enumerate(merged_segments)
                         if isinstance(s, dict) and s.get("segment_type") == "recap"),
                        len(merged_segments),
                    )
                merged_segments.insert(insert_idx, fallback)

        if merged_segments:
            normalized_result = {
                "teaching_brief": teaching_brief,
                "global_config": {
                    "teaching_style": (foundation_global.get("teaching_style") or advanced_global.get("teaching_style") or "thorough_classroom").strip(),
                    "target_audience": (foundation_global.get("target_audience") or advanced_global.get("target_audience") or "English native speakers learning Chinese").strip(),
                    "presenter_mode": (foundation_global.get("presenter_mode") or advanced_global.get("presenter_mode") or "voice_over").strip(),
                    "visual_style": (foundation_global.get("visual_style") or advanced_global.get("visual_style") or "blackboard_slide_deck").strip(),
                    "lesson_main_title": (foundation_global.get("lesson_main_title") or advanced_global.get("lesson_main_title") or lesson_title).strip() or lesson_title,
                },
                "segments": [
                    {
                        **self._normalize_segment(segment, index, lesson_title, brief=teaching_brief),
                        "segment_id": index,
                    }
                    for index, segment in enumerate(merged_segments, start=1)
                ],
            }
            print(f"  ✨ 教学讲解脚本完成，共生成 {len(normalized_result['segments'])} 个 Beat 化讲解片段。")
            return normalized_result

        return {
            "teaching_brief": teaching_brief,
            "global_config": {
                "teaching_style": "thorough_classroom",
                "target_audience": "English native speakers learning Chinese",
                "presenter_mode": "voice_over",
                "visual_style": "blackboard_slide_deck",
                "lesson_main_title": lesson_title,
            },
            "segments": [],
        }
