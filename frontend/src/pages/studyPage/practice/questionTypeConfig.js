import i18n from '../../../i18n';

// Short abbreviations for badge display (e.g. "翻译 · 中→日")
const LANG_ABBREV = {
    CN: { zh: '中', jp: '中', default: 'ZH' },
    EN: { zh: '英', jp: '英', default: 'EN' },
    JA: { zh: '日', jp: '日', default: 'JA' },
    FR: { zh: '法', jp: '仏', default: 'FR' },
    DE: { zh: '德', jp: '独', default: 'DE' },
    KO: { zh: '韩', jp: '韓', default: 'KO' },
    RU: { zh: '俄', jp: '露', default: 'RU' },
    ES: { zh: '西', jp: '西', default: 'ES' },
    PT: { zh: '葡', jp: '葡', default: 'PT' },
    VI: { zh: '越', jp: '越', default: 'VI' },
    TH: { zh: '泰', jp: '泰', default: 'TH' },
    AR: { zh: '阿', jp: 'ア', default: 'AR' },
    IT: { zh: '意', jp: '伊', default: 'IT' },
    ID: { zh: '印', jp: 'イ', default: 'ID' },
    MS: { zh: '马', jp: 'マ', default: 'MS' },
    HI: { zh: '印', jp: 'ヒ', default: 'HI' },
};

// Full language names for prompt label (e.g. "翻译成日文")
const LANG_NAME = {
    CN: { zh: '中文', jp: '中国語', fr: 'chinois', de: 'Chinesisch', en: 'Chinese', hi: 'चीनी' },
    EN: { zh: '英文', jp: '英語', fr: 'anglais', de: 'Englisch', en: 'English', hi: 'अंग्रेज़ी' },
    JA: { zh: '日文', jp: '日本語', fr: 'japonais', de: 'Japanisch', en: 'Japanese', hi: 'जापानी' },
    FR: { zh: '法文', jp: 'フランス語', fr: 'français', de: 'Französisch', en: 'French', hi: 'फ़्रेंच' },
    DE: { zh: '德文', jp: 'ドイツ語', fr: 'allemand', de: 'Deutsch', en: 'German', hi: 'जर्मन' },
    KO: { zh: '韩文', jp: '韓国語', fr: 'coréen', de: 'Koreanisch', en: 'Korean', hi: 'कोरियाई' },
    RU: { zh: '俄文', jp: 'ロシア語', fr: 'russe', de: 'Russisch', en: 'Russian', hi: 'रूसी' },
    ES: { zh: '西班牙文', jp: 'スペイン語', fr: 'espagnol', de: 'Spanisch', en: 'Spanish', hi: 'स्पेनिश' },
    PT: { zh: '葡萄牙文', jp: 'ポルトガル語', fr: 'portugais', de: 'Portugiesisch', en: 'Portuguese', hi: 'पुर्तगाली' },
    VI: { zh: '越南文', jp: 'ベトナム語', fr: 'vietnamien', de: 'Vietnamesisch', en: 'Vietnamese', hi: 'वियतनामी' },
    TH: { zh: '泰文', jp: 'タイ語', fr: 'thaïlandais', de: 'Thaïlandais', en: 'Thai', hi: 'थाई' },
    AR: { zh: '阿拉伯文', jp: 'アラビア語', fr: 'arabe', de: 'Arabisch', en: 'Arabic', hi: 'अरबी' },
    IT: { zh: '意大利文', jp: 'イタリア語', fr: 'italien', de: 'Italienisch', en: 'Italian', hi: 'इतालवी' },
    ID: { zh: '印尼文', jp: 'インドネシア語', fr: 'indonésien', de: 'Indonesisch', en: 'Indonesian', hi: 'इंडोनेशियाई' },
    MS: { zh: '马来文', jp: 'マレー語', fr: 'malais', de: 'Malaiisch', en: 'Malay', hi: 'मलय' },
    HI: { zh: '印地文', jp: 'ヒンディー語', fr: 'hindi', de: 'Hindi', en: 'Hindi', hi: 'हिन्दी' },
};

const TRANSLATE_VERB = { zh: '翻译', en: 'Translate', jp: '翻訳', fr: 'Traduire', de: 'Übersetzen', hi: 'अनुवाद' };
const SPEAK_VERB = { zh: '口语', en: 'Speak', jp: 'スピーキング', fr: 'Expression orale', de: 'Sprechen', hi: 'बोलें' };
const DICTATION_VERB = { zh: '听写', en: 'Dictation', jp: 'ディクテーション', fr: 'Dictée', de: 'Diktat', hi: 'श्रुतलेख' };
const TRANSLATE_INTO_FN = {
    zh: (tgt) => `翻译成${LANG_NAME[tgt]?.zh || tgt}`,
    en: (tgt) => `Translate into ${LANG_NAME[tgt]?.en || tgt}`,
    jp: (tgt) => `${LANG_NAME[tgt]?.jp || tgt}に翻訳してください`,
    fr: (tgt) => `Traduire en ${LANG_NAME[tgt]?.fr || tgt}`,
    de: (tgt) => `Ins ${LANG_NAME[tgt]?.de || tgt}ische übersetzen`,
    hi: (tgt) => `${LANG_NAME[tgt]?.hi || tgt} में अनुवाद करें`,
};
const SPEAK_INTO_FN = {
    zh: (tgt) => `说出${LANG_NAME[tgt]?.zh || tgt}`,
    en: (tgt) => `Speak ${LANG_NAME[tgt]?.en || tgt}`,
    jp: (tgt) => `${LANG_NAME[tgt]?.jp || tgt}で話してください`,
    fr: (tgt) => `Parler en ${LANG_NAME[tgt]?.fr || tgt}`,
    de: (tgt) => `${LANG_NAME[tgt]?.de || tgt} sprechen`,
    hi: (tgt) => `${LANG_NAME[tgt]?.hi || tgt} में बोलें`,
};
const DICTATION_INTO_FN = {
    zh: (tgt) => `${LANG_NAME[tgt]?.zh || tgt}听写`,
    en: (tgt) => `${LANG_NAME[tgt]?.en || tgt} dictation`,
    jp: (tgt) => `${LANG_NAME[tgt]?.jp || tgt}ディクテーション`,
    fr: (tgt) => `Dictée en ${LANG_NAME[tgt]?.fr || tgt}`,
    de: (tgt) => `${LANG_NAME[tgt]?.de || tgt}-Diktat`,
    hi: (tgt) => `${LANG_NAME[tgt]?.hi || tgt} श्रुतलेख`,
};

const LANG_CODE_ALIASES = {
    zh: 'zh',
    cn: 'zh',
    jp: 'ja',
    ja: 'ja',
    en: 'en',
    fr: 'fr',
    de: 'de',
    ko: 'ko',
    ru: 'ru',
    es: 'es',
    pt: 'pt',
    vi: 'vi',
    th: 'th',
    ar: 'ar',
    it: 'it',
    id: 'id',
    ms: 'ms',
    hi: 'hi',
};

const LABEL_CODE_ALIASES = {
    zh: 'CN',
    ja: 'JA',
    en: 'EN',
    fr: 'FR',
    de: 'DE',
    ko: 'KO',
    ru: 'RU',
    es: 'ES',
    pt: 'PT',
    vi: 'VI',
    th: 'TH',
    ar: 'AR',
    it: 'IT',
    id: 'ID',
    ms: 'MS',
    hi: 'HI',
};

const _uiLang = () => (i18n.language || 'en').split('-')[0].toLowerCase();
const _abbrev = (code, lang) => { const e = LANG_ABBREV[code?.toUpperCase()] || {}; return e[lang] || e.default || code?.toUpperCase() || '?'; };
const _buildTranslateBadge = (src, tgt) => { const l = _uiLang(); return `${TRANSLATE_VERB[l] || TRANSLATE_VERB.en} · ${_abbrev(src, l)}→${_abbrev(tgt, l)}`; };
const _buildSpeakBadge = (tgt) => { const l = _uiLang(); return `${SPEAK_VERB[l] || SPEAK_VERB.en} · ${LANG_NAME[tgt?.toUpperCase()]?.[l] || tgt}`; };
const _buildDictationBadge = (tgt) => { const l = _uiLang(); return `${DICTATION_VERB[l] || DICTATION_VERB.en} · ${LANG_NAME[tgt?.toUpperCase()]?.[l] || tgt}`; };
const _buildPromptLabel = (tgt) => { const l = _uiLang(); return (TRANSLATE_INTO_FN[l] || TRANSLATE_INTO_FN.en)(tgt?.toUpperCase()); };
const _buildSpeakPromptLabel = (tgt) => { const l = _uiLang(); return (SPEAK_INTO_FN[l] || SPEAK_INTO_FN.en)(tgt?.toUpperCase()); };
const _buildDictationPromptLabel = (tgt) => { const l = _uiLang(); return (DICTATION_INTO_FN[l] || DICTATION_INTO_FN.en)(tgt?.toUpperCase()); };

const normalizeLangCode = (value, fallback = 'zh') => {
    const normalized = String(value || '').trim().toLowerCase();
    return LANG_CODE_ALIASES[normalized] || fallback;
};

const toLabelLangCode = (value, fallback = 'CN') => LABEL_CODE_ALIASES[normalizeLangCode(value, '')] || fallback;

const pickFirstLang = (...values) => {
    for (const value of values) {
        const normalized = String(value || '').trim();
        if (normalized) return normalized;
    }
    return '';
};

const resolveTargetLanguage = (metadata = {}, fallback = 'zh') => normalizeLangCode(
    pickFirstLang(
        metadata.answer_language,
        metadata.answerLanguage,
        metadata.target_language,
        metadata.targetLanguage,
        metadata.speech_language,
        metadata.audio_language,
    ),
    fallback,
);

const resolveSupportLanguage = (metadata = {}, fallback = 'zh') => normalizeLangCode(
    pickFirstLang(
        metadata.prompt_language,
        metadata.promptLanguage,
        metadata.feedback_language,
        metadata.feedbackLanguage,
        metadata.support_language,
        metadata.supportLanguage,
        metadata.source_language,
        metadata.sourceLanguage,
    ),
    fallback,
);

const THEMES = {
    blue: {
        sparkle: 'text-blue-500',
        card: 'bg-blue-50/40 border-blue-100 shadow-blue-100/30',
        btn: 'bg-blue-600 text-white hover:bg-blue-700 shadow-blue-100',
        badgeBg: 'bg-blue-100',
        badgeText: 'text-blue-700',
    },
    emerald: {
        sparkle: 'text-emerald-500',
        card: 'bg-emerald-50/40 border-emerald-100 shadow-emerald-100/30',
        btn: 'bg-emerald-600 text-white hover:bg-emerald-700 shadow-emerald-100',
        badgeBg: 'bg-emerald-100',
        badgeText: 'text-emerald-700',
    },
    rose: {
        sparkle: 'text-rose-500',
        card: 'bg-rose-50/40 border-rose-100 shadow-rose-100/30',
        btn: 'bg-rose-600 text-white hover:bg-rose-700 shadow-rose-100',
        badgeBg: 'bg-rose-100',
        badgeText: 'text-rose-700',
    },
    indigo: {
        sparkle: 'text-indigo-500',
        card: 'bg-indigo-50/60 border-indigo-100 shadow-indigo-100/40',
        btn: 'bg-indigo-600 text-white hover:bg-indigo-700 shadow-indigo-100',
        badgeBg: 'bg-indigo-100',
        badgeText: 'text-indigo-700',
        btnActive: 'bg-indigo-700 shadow-indigo-300 scale-105',
        btnIdle: 'bg-indigo-600 hover:bg-indigo-700 shadow-indigo-200',
        ping: 'bg-indigo-400',
    },
    amber: {
        sparkle: 'text-amber-500',
        card: 'bg-amber-50/50 border-amber-100 shadow-amber-100/30',
        btn: 'bg-amber-600 text-white hover:bg-amber-700 shadow-amber-100',
        badgeBg: 'bg-amber-100',
        badgeText: 'text-amber-800',
    },
    teal: {
        sparkle: 'text-teal-500',
        card: 'bg-teal-50/50 border-teal-100 shadow-teal-100/30',
        btn: 'bg-teal-600 text-white hover:bg-teal-700 shadow-teal-100',
        badgeBg: 'bg-teal-100',
        badgeText: 'text-teal-800',
    },
};

const CONFIGS = {
    CN_TO_EN: {
        promptLabelKey: 'practice_prompt_cn_to_en',
        badgeKey: 'practice_badge_cn_to_en',
        promptMode: 'text',
        answerMode: 'text',
        answerLanguage: 'en',
        targetLanguage: 'en',
        supportLanguage: 'zh',
        ttsLanguage: 'zh',
        autoPlayPrompt: true,
        replayPrompt: true,
        showKnowledgeCard: true,
        theme: THEMES.blue,
    },
    EN_TO_CN: {
        promptLabelKey: 'practice_prompt_en_to_cn',
        badgeKey: 'practice_badge_en_to_cn',
        promptMode: 'text',
        answerMode: 'text',
        answerLanguage: 'zh',
        targetLanguage: 'zh',
        supportLanguage: 'en',
        ttsLanguage: 'en',
        replayPrompt: false,
        showKnowledgeCard: true,
        theme: THEMES.emerald,
    },
    EN_TO_CN_SPEAK: {
        promptLabelKey: 'practice_prompt_en_to_cn',
        badgeKey: 'practice_badge_speak',
        promptMode: 'text',
        answerMode: 'speech',
        answerLanguage: 'zh',
        targetLanguage: 'zh',
        supportLanguage: 'en',
        speechLanguage: 'zh',
        ttsLanguage: 'en',
        replayPrompt: false,
        showKnowledgeCard: true,
        theme: THEMES.rose,
    },
    CN_LISTEN_WRITE: {
        promptLabelKey: 'practice_prompt_cn_listen_write',
        badgeKey: 'practice_badge_dictation',
        promptMode: 'listen_write',
        answerMode: 'text',
        answerLanguage: 'zh',
        targetLanguage: 'zh',
        supportLanguage: 'en',
        audioLanguage: 'zh',
        ttsLanguage: 'zh',
        showKnowledgeCard: true,
        theme: THEMES.indigo,
    },
    PATTERN_DRILL: {
        promptLabelKey: 'practice_prompt_pattern_replace',
        badgeKey: 'practice_badge_pattern_drill',
        promptMode: 'pattern',
        answerMode: 'text',
        answerLanguage: 'en',
        targetLanguage: 'en',
        supportLanguage: 'zh',
        ttsLanguage: 'zh',
        replayPrompt: false,
        showKnowledgeCard: false,
        theme: THEMES.amber,
    },
    SUPPORT_TO_TARGET: {
        promptLabelKey: 'practice_prompt_pattern_replace',
        badgeKey: 'practice_badge_pattern_drill',
        promptMode: 'pattern',
        answerMode: 'text',
        answerLanguage: 'en',
        targetLanguage: 'en',
        supportLanguage: 'zh',
        ttsLanguage: 'zh',
        replayPrompt: false,
        showKnowledgeCard: false,
        theme: THEMES.amber,
    },
    TARGET_TO_SUPPORT: {
        promptLabelKey: 'practice_prompt_understand_english',
        badgeKey: 'practice_badge_en_to_cn',
        promptMode: 'text',
        answerMode: 'text',
        answerLanguage: 'zh',
        targetLanguage: 'zh',
        supportLanguage: 'en',
        ttsLanguage: 'en',
        replayPrompt: true,
        showKnowledgeCard: false,
        theme: THEMES.emerald,
    },
    TARGET_LISTEN_WRITE: {
        promptLabelKey: 'practice_prompt_en_listen_write',
        badgeKey: 'practice_badge_english_dictation',
        promptMode: 'listen_write',
        answerMode: 'text',
        answerLanguage: 'en',
        targetLanguage: 'en',
        supportLanguage: 'zh',
        audioLanguage: 'en',
        ttsLanguage: 'en',
        showKnowledgeCard: false,
        theme: THEMES.indigo,
    },
    TARGET_SPEAK: {
        promptLabelKey: 'practice_prompt_speak_english',
        badgeKey: 'practice_badge_speak_english',
        promptMode: 'text',
        answerMode: 'speech',
        answerLanguage: 'en',
        targetLanguage: 'en',
        supportLanguage: 'zh',
        speechLanguage: 'en',
        ttsLanguage: 'zh',
        replayPrompt: false,
        showKnowledgeCard: false,
        theme: THEMES.teal,
    },
};

const FALLBACK_CONFIG = {
    promptLabelKey: 'practice_prompt_cn_to_en',
    badgeKey: 'practice_badge_cn_to_en',
    promptMode: 'text',
    answerMode: 'text',
    answerLanguage: 'en',
    targetLanguage: 'en',
    supportLanguage: 'zh',
    ttsLanguage: 'zh',
    showKnowledgeCard: false,
    theme: THEMES.blue,
};

const withResolvedLanguages = (config, metadata = {}) => {
    const targetLanguage = resolveTargetLanguage(metadata, config.targetLanguage || config.answerLanguage || 'zh');
    const supportLanguage = resolveSupportLanguage(
        metadata,
        config.supportLanguage || config.ttsLanguage || (targetLanguage === 'zh' ? 'en' : 'zh'),
    );
    const ttsLanguage = normalizeLangCode(
        metadata.tts_language || config.ttsLanguage || config.audioLanguage || supportLanguage,
        supportLanguage,
    );
    const isChinesePrompt = config.promptMode !== 'listen_write' && ttsLanguage === 'zh';

    return {
        ...config,
        answerLanguage: normalizeLangCode(config.answerLanguage || targetLanguage, targetLanguage),
        targetLanguage,
        supportLanguage,
        speechLanguage: normalizeLangCode(metadata.speech_language || config.speechLanguage || targetLanguage, targetLanguage),
        audioLanguage: normalizeLangCode(metadata.audio_language || config.audioLanguage || config.ttsLanguage || supportLanguage, supportLanguage),
        ttsLanguage,
        autoPlayPrompt: Boolean(config.autoPlayPrompt || isChinesePrompt),
        replayPrompt: Boolean(config.replayPrompt || isChinesePrompt),
    };
};

const buildCanonicalSpeakConfig = (metadata = {}) => {
    const targetLanguage = resolveTargetLanguage(metadata, normalizeLangCode(metadata.speech_language, 'zh'));
    const supportLanguage = resolveSupportLanguage(
        metadata,
        normalizeLangCode(metadata.audio_language, targetLanguage === 'zh' ? 'en' : 'zh'),
    );
    const labelCode = toLabelLangCode(targetLanguage, 'CN');

    return withResolvedLanguages({
        promptMode: 'text',
        answerMode: 'speech',
        answerLanguage: targetLanguage,
        targetLanguage,
        supportLanguage,
        speechLanguage: targetLanguage,
        audioLanguage: supportLanguage,
        ttsLanguage: supportLanguage,
        replayPrompt: false,
        autoPlayPrompt: false,
        showKnowledgeCard: metadata.show_knowledge_card ?? targetLanguage === 'zh',
        badgeLabel: _buildSpeakBadge(labelCode),
        badgeKey: null,
        promptLabel: _buildSpeakPromptLabel(labelCode),
        promptLabelKey: null,
        theme: targetLanguage === 'zh' ? THEMES.rose : THEMES.teal,
    }, metadata);
};

const buildCanonicalListenWriteConfig = (metadata = {}) => {
    const targetLanguage = resolveTargetLanguage(metadata, normalizeLangCode(metadata.audio_language, 'zh'));
    const supportLanguage = resolveSupportLanguage(metadata, targetLanguage === 'zh' ? 'en' : 'zh');
    const labelCode = toLabelLangCode(targetLanguage, 'CN');

    return withResolvedLanguages({
        promptMode: 'listen_write',
        answerMode: 'text',
        answerLanguage: targetLanguage,
        targetLanguage,
        supportLanguage,
        audioLanguage: targetLanguage,
        ttsLanguage: targetLanguage,
        replayPrompt: false,
        showKnowledgeCard: metadata.show_knowledge_card ?? targetLanguage === 'zh',
        badgeLabel: _buildDictationBadge(labelCode),
        badgeKey: null,
        promptLabel: _buildDictationPromptLabel(labelCode),
        promptLabelKey: null,
        theme: THEMES.indigo,
    }, metadata);
};

const buildCanonicalTranslateConfig = (metadata = {}) => {
    const promptLanguage = normalizeLangCode(
        metadata.prompt_language || metadata.promptLanguage || metadata.feedback_language,
        'zh',
    );
    const answerLanguage = resolveTargetLanguage(metadata, 'en');
    const sourceCode = toLabelLangCode(promptLanguage, 'CN');
    const answerCode = toLabelLangCode(answerLanguage, 'EN');

    return withResolvedLanguages({
        promptMode: 'text',
        answerMode: 'text',
        answerLanguage,
        targetLanguage: answerLanguage,
        supportLanguage: promptLanguage,
        ttsLanguage: promptLanguage,
        replayPrompt: false,
        autoPlayPrompt: false,
        showKnowledgeCard: metadata.show_knowledge_card ?? false,
        badgeLabel: _buildTranslateBadge(sourceCode, answerCode),
        badgeKey: null,
        promptLabel: _buildPromptLabel(answerCode),
        promptLabelKey: null,
        theme: answerLanguage === 'zh' ? THEMES.emerald : THEMES.blue,
    }, metadata);
};

const buildCanonicalPatternConfig = (metadata = {}) => {
    const promptLanguage = normalizeLangCode(
        metadata.prompt_language || metadata.promptLanguage || metadata.feedback_language,
        'zh',
    );
    const answerLanguage = resolveTargetLanguage(metadata, 'en');
    const answerCode = toLabelLangCode(answerLanguage, 'EN');

    return withResolvedLanguages({
        promptMode: 'pattern',
        answerMode: 'text',
        answerLanguage,
        targetLanguage: answerLanguage,
        supportLanguage: promptLanguage,
        ttsLanguage: promptLanguage,
        replayPrompt: false,
        showKnowledgeCard: false,
        badgeLabel: `${TRANSLATE_VERB[_uiLang()] || TRANSLATE_VERB.en} · ${_abbrev(toLabelLangCode(promptLanguage, 'CN'), _uiLang())}→${_abbrev(answerCode, _uiLang())}`,
        badgeKey: null,
        promptLabel: _buildPromptLabel(answerCode),
        promptLabelKey: null,
        theme: THEMES.amber,
    }, metadata);
};

export const getQuestionTypeConfig = (question) => {
    const type = String(question?.question_type || '').trim().toUpperCase();
    const metadata = question?.metadata || {};

    if (type === 'TRANSLATE') {
        return buildCanonicalTranslateConfig(metadata);
    }

    if (['PATTERN_DRILL', 'PARTICLE_FILL', 'CONJUGATION', 'TONE_MARKING', 'MEASURE_WORD_FILL'].includes(type)) {
        return buildCanonicalPatternConfig(metadata);
    }

    if (['SENTENCE_SOURCE_TO_TARGET', 'SENTENCE_TARGET_TO_SOURCE', 'VOCAB_SOURCE_TO_TARGET', 'VOCAB_TARGET_TO_SOURCE'].includes(type)) {
        return buildCanonicalTranslateConfig(metadata);
    }

    if (type === 'SPEAK') {
        return buildCanonicalSpeakConfig(metadata);
    }

    if (type === 'LISTEN_WRITE') {
        return buildCanonicalListenWriteConfig(metadata);
    }

    const exact = CONFIGS[type];
    if (exact) {
        return withResolvedLanguages(exact, metadata);
    }

    // Dynamic resolution for localized variants: CN_TO_JA, FR_TO_CN, JA_TO_CN_SPEAK, etc.
    let m;
    if ((m = type.match(/^CN_TO_(\w+)$/))) {
        const targetLanguage = normalizeLangCode(m[1], 'en');
        const supportLanguage = 'zh';
        const labelCode = toLabelLangCode(targetLanguage, 'EN');
        return withResolvedLanguages({
            ...CONFIGS.CN_TO_EN,
            badgeLabel: _buildTranslateBadge('CN', labelCode),
            badgeKey: null,
            promptLabel: _buildPromptLabel(labelCode),
            promptLabelKey: null,
            answerLanguage: targetLanguage,
            targetLanguage,
            supportLanguage,
            speechLanguage: targetLanguage,
            audioLanguage: supportLanguage,
        }, metadata);
    }
    if ((m = type.match(/^(\w+)_TO_CN_SPEAK$/))) {
        return buildCanonicalSpeakConfig({
            ...metadata,
            target_language: 'zh',
            support_language: normalizeLangCode(m[1], 'en'),
            speech_language: metadata.speech_language || 'zh',
            audio_language: metadata.audio_language || normalizeLangCode(m[1], 'en'),
            show_knowledge_card: metadata.show_knowledge_card ?? true,
        });
    }
    if ((m = type.match(/^(\w+)_TO_CN$/))) {
        const supportLanguage = normalizeLangCode(m[1], 'en');
        return withResolvedLanguages({
            ...CONFIGS.EN_TO_CN,
            badgeLabel: _buildTranslateBadge(toLabelLangCode(supportLanguage, 'EN'), 'CN'),
            badgeKey: null,
            promptLabel: _buildPromptLabel('CN'),
            promptLabelKey: null,
            targetLanguage: 'zh',
            supportLanguage,
            ttsLanguage: supportLanguage,
        }, metadata);
    }
    if ((m = type.match(/^(\w+)_LISTEN_WRITE$/))) {
        return buildCanonicalListenWriteConfig({
            ...metadata,
            target_language: normalizeLangCode(m[1], 'en'),
            audio_language: metadata.audio_language || normalizeLangCode(m[1], 'en'),
            support_language: metadata.support_language || metadata.source_language || 'zh',
            show_knowledge_card: metadata.show_knowledge_card ?? false,
        });
    }
    if ((m = type.match(/^(\w+)_SPEAK$/))) {
        return buildCanonicalSpeakConfig({
            ...metadata,
            target_language: normalizeLangCode(m[1], 'en'),
            speech_language: metadata.speech_language || normalizeLangCode(m[1], 'en'),
            support_language: metadata.support_language || metadata.source_language || 'zh',
            audio_language: metadata.audio_language || metadata.support_language || metadata.source_language || 'zh',
            show_knowledge_card: metadata.show_knowledge_card ?? false,
        });
    }

    const base = FALLBACK_CONFIG;
    return withResolvedLanguages(base, metadata);
};

export const isListenWriteQuestion = (question) =>
    getQuestionTypeConfig(question).promptMode === 'listen_write';

export const isSpeechQuestion = (question) =>
    getQuestionTypeConfig(question).answerMode === 'speech' ||
    question?.metadata?.answer_mode === 'speech';

export const getQuestionContext = (question) => {
    const metadata = question?.metadata || {};
    return metadata.context || metadata || {};
};
