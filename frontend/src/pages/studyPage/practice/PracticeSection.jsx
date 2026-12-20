import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { useTranslation } from 'react-i18next';
import { Loader2, Send, Sparkles } from 'lucide-react';
import apiClient, { renewLessonAudioUrl } from '../../../api/apiClient';
import { claimGlobalAudio, releaseGlobalAudio } from '../../../utils/audioPlayback';
import AIThinkingIndicator from './components/AIThinkingIndicator';
import PracticeAnswerPanel from './components/PracticeAnswerPanel';
import PracticeFeedbackPanel from './components/PracticeFeedbackPanel';
import PracticePromptCard from './components/PracticePromptCard';
import usePracticeKeyboardShortcuts from './hooks/usePracticeKeyboardShortcuts';
import usePracticeKnowledgeDetails from './hooks/usePracticeKnowledgeDetails';
import usePracticeFlow from './hooks/usePracticeFlow';
import useSpeechPractice from './hooks/useSpeechPractice';
import { getQuestionTypeConfig, isListenWriteQuestion } from './questionTypeConfig';
import { getLangName } from './utils/langDetect';

const fadeInUp = {
    hidden: { opacity: 0, y: 15 },
    show: { opacity: 1, y: 0, transition: { type: 'spring', stiffness: 100, damping: 20 } }
};

const staggerContainer = {
    hidden: { opacity: 0 },
    show: { opacity: 1, transition: { staggerChildren: 0.08 } }
};

const toApiLessonId = (value) => {
    if (typeof value === 'number' && Number.isFinite(value)) return value;
    const digits = String(value || '').match(/\d+/)?.[0];
    return digits ? Number(digits) : value;
};

const audioLookupKeys = (item) => {
    const keys = [];
    if (item?.line_ref != null) keys.push(`line:${item.line_ref}`);
    if (item?.audio_id) keys.push(`audio:${item.audio_id}`);
    if (item?.source_section && item?.source_ref != null) keys.push(`${item.source_section}:${item.source_ref}`);
    return keys;
};

const questionAudioLookupKeys = (metadata = {}) => {
    const context = metadata.context || {};
    const keys = [];
    const lineRef = metadata.line_ref ?? context.line_ref;
    const audioId = metadata.audio_id ?? context.audio_id;
    const sourceSection = metadata.source_section ?? context.source_section;
    const sourceRef = metadata.source_ref ?? context.source_ref;
    if (lineRef != null) keys.push(`line:${lineRef}`);
    if (audioId) keys.push(`audio:${audioId}`);
    if (sourceSection && sourceRef != null) keys.push(`${sourceSection}:${sourceRef}`);
    return keys;
};

export default function PracticeSection({ questions, isReview, onAllDone, courseId, lessonId, lessonAudioAssets, initialIndex = 0 }) {
    const { t, i18n } = useTranslation();
    const [currentIndex, setCurrentIndex] = useState(0);
    const [isFocused, setIsFocused] = useState(false);

    const inputRef = useRef(null);
    const speechActionsRef = useRef(null);
    const speechPrimaryButtonRef = useRef(null);
    const speechSubmitButtonRef = useRef(null);
    const lastAutoPlayedKeyRef = useRef('');

    useEffect(() => {
        const safeIndex = Number.isInteger(initialIndex)
            ? Math.max(0, Math.min(initialIndex, Math.max(questions.length - 1, 0)))
            : 0;
        setCurrentIndex(safeIndex);
    }, [initialIndex, questions]);

    const currentQuestion = questions[currentIndex];
    const questionConfig = useMemo(() => getQuestionTypeConfig(currentQuestion), [currentQuestion]);
    const isListenWrite = isListenWriteQuestion(currentQuestion);
    const qType = currentQuestion?.question_type;
    const qTheme = questionConfig.theme;
    const practiceLabel = isReview ? t('practice_compact_review') : t('practice_compact_lesson');
    const practiceBadgeLabel = questionConfig.badgeLabel || t(questionConfig.badgeKey);

    // Build stable audio lookup from lesson_audio_assets.
    const lineRefAudioMap = useMemo(() => {
        const items = lessonAudioAssets?.items;
        if (!Array.isArray(items)) return {};
        const entries = [];
        items.forEach((item) => {
            audioLookupKeys(item).forEach((key) => entries.push([key, item]));
        });
        return Object.fromEntries(entries);
    }, [lessonAudioAssets]);

    const playLineAudio = useCallback((audioKey) => {
        const item = lineRefAudioMap[audioKey];
        const url = item?.audio_url;
        const assetRef = item?.audio_id
            ? `audio:${item.audio_id}`
            : item?.line_ref != null
                ? `line:${item.line_ref}`
                : '';
        if (!url && !assetRef) return;

        const audio = new Audio(url || '');
        let hasRenewed = false;
        const cleanup = () => {
            releaseGlobalAudio(audio);
        };
        const renewAndReplay = async () => {
            if (hasRenewed || !assetRef) {
                cleanup();
                return;
            }
            hasRenewed = true;
            try {
                const renewed = await renewLessonAudioUrl({
                    courseId,
                    lessonId,
                    assetRef,
                });
                if (!renewed?.audio_url) throw new Error('missing renewed URL');
                audio.src = renewed.audio_url;
                await audio.play();
            } catch (error) {
                console.error('刷新练习音频链接失败:', error);
                cleanup();
            }
        };
        claimGlobalAudio(audio);
        audio.onpause = cleanup;
        audio.onended = cleanup;
        audio.onerror = () => { void renewAndReplay(); };
        if (url) {
            audio.play().catch(() => { void renewAndReplay(); });
        } else {
            void renewAndReplay();
        }
    }, [lineRefAudioMap, courseId, lessonId]);

    const {
        speechMode,
        speechConfig,
        isRecording,
        isTranscribing,
        speechTranscript,
        speechMeta,
        recordingSeconds,
        recordAttempts,
        speechError,
        liveWaveform,
        lowConfidence,
        setSpeechError,
        handleStartRecording,
        handleStopRecording,
        cleanupMedia,
        resetSpeechState
    } = useSpeechPractice({
        currentQuestion,
        onTranscriptReady: null,
        onResetFeedback: null,
        t
    });

    const {
        userAnswer,
        setUserAnswer,
        lastSubmittedAnswer,
        isEvaluating,
        feedback,
        knowledgeDetails,
        setKnowledgeDetails,
        typedFeedbackMessage,
        activeAnswer,
        speechShouldRetry,
        hasSpeechTranscript,
        isPerfectFeedback,
        isTypingFeedback,
        isResubmitDisabled,
        feedbackTone,
        langWarning,
        handleSubmit,
        handleForfeit,
    } = usePracticeFlow({
        currentQuestion,
        t,
        speechMode,
        speechTranscript,
        speechMeta,
        isRecording,
        isTranscribing,
        lowConfidence,
        setSpeechError,
        cleanupMedia,
        resetSpeechState,
        answerLanguage: questionConfig.answerLanguage,
    });

    useEffect(() => {
        setUserAnswer(speechMode ? speechTranscript : '');
    }, [speechMode, speechTranscript, setUserAnswer]);

    const primaryButtonClass = qTheme.btn;
    const secondaryButtonClass = 'bg-slate-900 text-white hover:bg-slate-800 shadow-slate-200';
    const textPromptLabel = questionConfig.promptLabel || t(questionConfig.promptLabelKey);
    const speechPreviewText = speechTranscript
        || (isRecording
            ? t('speech_preview_recording')
            : isTranscribing
                ? t('speech_preview_transcribing')
                : t('speech_preview_idle'));
    const speechInlineHint = isTranscribing
        ? { tone: 'bg-sky-50 text-sky-700 border-sky-100', text: t('speech_hint_transcribing'), emphasis: 'info' }
        : speechError
            ? {
                tone: lowConfidence ? 'bg-amber-50 text-amber-700 border-amber-100' : 'bg-rose-50 text-rose-700 border-rose-100',
                text: speechError,
                emphasis: lowConfidence ? 'warning' : 'error'
            }
            : null;
    const config = feedbackTone;

    const langWarningText = (() => {
        if (!langWarning || !questionConfig.answerLanguage) return null;
        const name = getLangName(questionConfig.answerLanguage, i18n.language);
        return t('practice_answer_language_warning', { language: name });
    })();

    const playAudio = useCallback((text, language = 'zh') => {
        if (!text) return;
        const API_BASE = import.meta.env.VITE_APP_API_BASE_URL;
        const params = new URLSearchParams({ text, language });
        const audio = new Audio(`${API_BASE}/study/tts?${params.toString()}`);
        claimGlobalAudio(audio);
        audio.onpause = () => releaseGlobalAudio(audio);
        audio.onended = () => releaseGlobalAudio(audio);
        audio.onerror = (event) => {
            console.warn('题目音频加载失败:', { text, language, event });
            releaseGlobalAudio(audio);
        };
        audio.play().catch((error) => {
            console.warn('题目音频自动播放被拦截或失败:', { text, language, error });
            releaseGlobalAudio(audio);
        });
    }, []);

    const playQuestionAudio = useCallback(() => {
        if (!currentQuestion) return;
        const audioKey = questionAudioLookupKeys(currentQuestion.metadata).find((key) => lineRefAudioMap[key]);
        if (audioKey) {
            playLineAudio(audioKey);
            return;
        }
        const fallbackText = isListenWrite
            ? ''
            : currentQuestion.original_text;
        playAudio(fallbackText, questionConfig.audioLanguage || questionConfig.ttsLanguage || 'zh');
    }, [currentQuestion, isListenWrite, lineRefAudioMap, playAudio, playLineAudio, questionConfig.audioLanguage, questionConfig.ttsLanguage]);

    const focusAndMoveCursorToEnd = useCallback(() => {
        if (inputRef.current) {
            const len = userAnswer.length;
            inputRef.current.focus();
            inputRef.current.setSelectionRange(len, len);
        }
    }, [userAnswer]);

    const handleNext = () => {
        if (currentIndex < questions.length - 1) {
            setCurrentIndex((prev) => prev + 1);
        } else {
            onAllDone();
        }
    };

    useEffect(() => {
        if (!currentQuestion || isListenWrite || isRecording || feedback || !questionConfig.autoPlayPrompt || !currentQuestion.original_text) return;

        const questionKey = `${currentQuestion.item_id || currentQuestion.question_id || currentIndex}:${currentQuestion.original_text || ''}`;
        if (lastAutoPlayedKeyRef.current === questionKey) return;

        const timer = setTimeout(() => {
            lastAutoPlayedKeyRef.current = questionKey;
            playAudio(currentQuestion.original_text, questionConfig.ttsLanguage || 'zh');
        }, 250);

        return () => clearTimeout(timer);
    }, [currentQuestion, currentIndex, feedback, isListenWrite, isRecording, playAudio, questionConfig.autoPlayPrompt, questionConfig.ttsLanguage]);

    // Auto-play dialogue/audio prompt when arriving at a listen-write question.
    useEffect(() => {
        if (!currentQuestion || !isListenWrite) return;

        const questionKey = `lw-${currentQuestion.item_id || currentQuestion.question_id || currentIndex}`;
        if (lastAutoPlayedKeyRef.current === questionKey) return;

        const timer = setTimeout(() => {
            lastAutoPlayedKeyRef.current = questionKey;
            playQuestionAudio();
        }, 350);
        return () => clearTimeout(timer);
    }, [currentQuestion, currentIndex, isListenWrite, playQuestionAudio]);

    useEffect(() => {
        if (!questions?.length || !courseId || !lessonId || isReview) return;
        const syncProgress = async () => {
            try {
                await apiClient.post('/study/practice_progress', {
                    course_id: Number(courseId),
                    lesson_id: toApiLessonId(lessonId),
                    current_index: currentIndex,
                });
            } catch (e) {
                console.error('同步练习进度失败:', e);
            }
        };
        syncProgress();
    }, [currentIndex, questions, courseId, lessonId, isReview]);

    useEffect(() => {
        if (speechMode) return;
        if (!feedback && !inputRef.current) return;

        if (!feedback && inputRef.current) {
            const timer = setTimeout(() => { focusAndMoveCursorToEnd(); }, 100);
            return () => clearTimeout(timer);
        }
        if (feedback && feedback.level === 1) {
            focusAndMoveCursorToEnd();
        }
    }, [currentIndex, feedback, focusAndMoveCursorToEnd, speechMode, userAnswer]);

    usePracticeKnowledgeDetails({
        feedback,
        currentQuestion,
        setKnowledgeDetails,
        enabled: questionConfig.showKnowledgeCard,
    });

    useEffect(() => {
        if (!speechMode) return;
        const timer = setTimeout(() => {
            const shouldFocusSubmit = !feedback && !isRecording && !isTranscribing && hasSpeechTranscript && !lowConfidence && !speechShouldRetry;
            if (shouldFocusSubmit) {
                speechSubmitButtonRef.current?.focus();
            } else {
                speechPrimaryButtonRef.current?.focus();
            }
        }, 80);
        return () => clearTimeout(timer);
    }, [speechMode, currentIndex, feedback, isRecording, isTranscribing, hasSpeechTranscript, lowConfidence, speechShouldRetry]);

    usePracticeKeyboardShortcuts({
        speechMode,
        feedback,
        inputRef,
        userAnswer,
        lastSubmittedAnswer,
        handleSubmit,
        handleNext,
        speechActionsRef,
        speechTranscript,
        isRecording,
        isTranscribing,
        lowConfidence,
        speechShouldRetry,
        handleStartRecording,
        handleStopRecording,
        isListenWrite,
        onPlayAudio: isListenWrite
            ? playQuestionAudio
            : questionConfig.replayPrompt
                ? () => playAudio(currentQuestion.original_text, questionConfig.ttsLanguage || 'zh')
                : null,
    });

    if (!currentQuestion) return null;

    const speechPrimaryLabel = isRecording
        ? t('speech_stop_recording')
        : hasSpeechTranscript
            ? t('practice_retry_speech')
            : t('speech_start_recording');
    const speechPrimaryTone = isRecording || !hasSpeechTranscript || lowConfidence || speechShouldRetry
        ? primaryButtonClass
        : secondaryButtonClass;

    return (
        <AnimatePresence mode="wait">
            <motion.div
                key={`practice-${i18n.language}`}
                variants={staggerContainer}
                initial="hidden"
                animate="show"
                exit={{ opacity: 0, y: -10, transition: { duration: 0.18 } }}
                className="max-w-5xl mx-auto px-6 pt-14 pb-0"
            >
                <motion.div variants={fadeInUp} initial="hidden" animate="show" className="mb-6 flex flex-wrap items-center justify-center gap-x-5 gap-y-2">
                    <div className="flex items-center gap-2.5">
                        <Sparkles className={`${qTheme.sparkle} shrink-0`} size={24} />
                        <p className="text-xl font-black tracking-tight text-slate-800 sm:text-2xl">
                            {practiceLabel}
                            <span className="mx-2.5 text-slate-300">·</span>
                            <span className={qTheme.sparkle}>{practiceBadgeLabel}</span>
                        </p>
                    </div>
                    <div className="rounded-full bg-slate-200/50 px-4 py-1.5 text-base font-black tracking-tighter text-slate-500 sm:text-lg">
                        {currentIndex + 1} / {questions.length}
                    </div>
                </motion.div>

                <PracticePromptCard
                    fadeInUp={fadeInUp}
                    promptLabel={textPromptLabel}
                    originalText={isListenWrite ? null : currentQuestion.original_text}
                    questionType={qType}
                    currentQuestion={currentQuestion}
                    showBadge={false}
                    onPlayAudio={
                        isListenWrite
                            ? playQuestionAudio
                            : questionConfig.replayPrompt
                                ? () => playAudio(currentQuestion.original_text, questionConfig.ttsLanguage || 'zh')
                                : null
                    }
                />

                <motion.div variants={fadeInUp} initial="hidden" animate="show" className={`p-6 md:p-7 rounded-[2.5rem] shadow-xl border transition-colors ${qTheme.card}`}>
                    <PracticeAnswerPanel
                        speechMode={speechMode}
                        value={userAnswer}
                        inputRef={inputRef}
                        onChange={(e) => setUserAnswer(e.target.value)}
                        onFocus={() => setIsFocused(true)}
                        onBlur={() => setIsFocused(false)}
                        placeholder={isFocused ? '' : t('practice_input_placeholder')}
                        disabled={feedback && feedback.level >= 2}
                        isFocused={isFocused}
                        statusTone={feedback ? config?.inputTone : null}
                        isRecording={isRecording}
                        isTranscribing={isTranscribing}
                        recordAttempts={recordAttempts}
                        maxDurationSec={speechConfig.max_duration_sec}
                        recordingSeconds={recordingSeconds}
                        liveWaveform={liveWaveform}
                        speechPreviewText={speechPreviewText}
                        speechInlineHint={speechInlineHint}
                        onPrimaryAction={isRecording ? handleStopRecording : handleStartRecording}
                        primaryLabel={speechPrimaryLabel}
                        primaryDisabled={isTranscribing}
                        showSubmit={hasSpeechTranscript && !isRecording && !isTranscribing}
                        onSubmit={handleSubmit}
                        submitDisabled={!activeAnswer.trim() || isEvaluating || lowConfidence || speechShouldRetry}
                        onForfeit={handleForfeit}
                        forfeitDisabled={isRecording || isTranscribing || isEvaluating}
                        isEvaluating={isEvaluating}
                        primaryButtonRef={speechMode ? speechPrimaryButtonRef : undefined}
                        submitButtonRef={speechMode ? speechSubmitButtonRef : undefined}
                        actionsRef={speechMode ? speechActionsRef : undefined}
                        primaryButtonClass={speechPrimaryTone}
                        secondaryButtonClass={secondaryButtonClass}
                    />

                    <AnimatePresence>
                        {!feedback && langWarningText && (
                            <motion.div
                                key="lang-warning"
                                initial={{ opacity: 0, y: -6 }}
                                animate={{ opacity: 1, y: 0 }}
                                exit={{ opacity: 0, y: -6 }}
                                className="mb-3 px-5 py-3 rounded-2xl bg-amber-50 border border-amber-200 text-amber-700 text-sm font-bold text-center"
                            >
                                ⚠️ {langWarningText}
                            </motion.div>
                        )}
                    </AnimatePresence>

                    <AnimatePresence mode="wait">
                        {!feedback && !isEvaluating ? (
                            !speechMode && (
                                <motion.div key="text-actions" className="flex flex-col gap-3">
                                    <motion.button
                                        whileTap={{ scale: 0.98 }}
                                        onClick={handleSubmit}
                                        disabled={!userAnswer.trim() || isEvaluating}
                                        className={`w-full py-5 rounded-[1.2rem] font-black text-xl disabled:bg-slate-200 transition-all flex items-center justify-center gap-3 shadow-lg ${primaryButtonClass}`}
                                    >
                                        {isEvaluating ? <Loader2 className="animate-spin" /> : <Send size={22} />}
                                        {isEvaluating ? t('practice_evaluating') : t('practice_submit')}
                                    </motion.button>
                                    <button
                                        onClick={handleForfeit}
                                        disabled={isEvaluating}
                                        className={`w-full py-5 rounded-[1.2rem] font-black text-xl transition-all flex items-center justify-center gap-3 shadow-lg ${secondaryButtonClass}`}
                                    >
                                        {t('practice_forfeit')}
                                        <span className="text-xs font-normal opacity-50 tracking-widest uppercase">Tab+Enter</span>
                                    </button>
                                </motion.div>
                            )
                        ) : feedback ? (
                            <PracticeFeedbackPanel
                                feedback={feedback}
                                isPerfectFeedback={isPerfectFeedback}
                                isTypingFeedback={isTypingFeedback}
                                typedFeedbackMessage={typedFeedbackMessage}
                                speechMode={speechMode}
                                onRetry={speechMode ? handleStartRecording : handleSubmit}
                                onForfeit={handleForfeit}
                                onSkip={handleNext}
                                onNext={handleNext}
                                retryDisabled={speechMode ? (isRecording || isTranscribing) : isResubmitDisabled}
                                currentIndex={currentIndex}
                                totalQuestions={questions.length}
                                isBusy={isTranscribing}
                                primaryButtonRef={speechMode ? speechPrimaryButtonRef : undefined}
                                actionsRef={speechMode ? speechActionsRef : undefined}
                                primaryButtonClass={primaryButtonClass}
                                secondaryButtonClass={secondaryButtonClass}
                                currentQuestion={currentQuestion}
                                knowledgeDetails={knowledgeDetails}
                                showKnowledgeCard={questionConfig.showKnowledgeCard}
                            />
                        ) : (
                            <motion.div
                                key="thinking-area"
                                initial={{ opacity: 0, y: 10 }}
                                animate={{ opacity: 1, y: 0 }}
                                exit={{ opacity: 0, y: -3, scale: 0.985, filter: 'blur(2px)' }}
                                transition={{ duration: 0.28, ease: 'easeOut' }}
                                className="space-y-5"
                            >
                                <AIThinkingIndicator />
                            </motion.div>
                        )}
                    </AnimatePresence>
                </motion.div>
            </motion.div>
        </AnimatePresence>
    );
}
