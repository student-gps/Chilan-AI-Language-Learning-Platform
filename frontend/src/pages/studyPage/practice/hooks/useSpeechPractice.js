import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { transcribeSpeech } from '../../../../api/apiClient';
import { getQuestionTypeConfig, isSpeechQuestion } from '../questionTypeConfig';

const DEFAULT_SPEECH_CONFIG = {
    min_asr_confidence: 0.6,
    max_attempts: 3,
    max_duration_sec: 15
};

const RECORDER_MIME_TYPES = [
    'audio/webm;codecs=opus',
    'audio/webm',
    'audio/mp4'
];

const FRONTEND_NOISE_TRANSCRIPT_PATTERNS = [
    /amara\.org/i,
    /^字幕\s*(?:by|由)\s*.+$/i,
    /^字幕(?:由)?.*(?:提供|制作).*$/i,
    /^subtitles?\s*by\s*.+$/i,
    /^caption(?:s)?\s*by\s*.+$/i
];

const toOptionalFiniteNumber = (value) => {
    if (value === null || value === undefined || value === '') return null;
    const numeric = Number(value);
    return Number.isFinite(numeric) ? numeric : null;
};

const normalizeSpeechConfig = (question) => {
    const raw = question?.metadata?.speech_eval_config || {};
    const maxAttempts = toOptionalFiniteNumber(raw.max_attempts);
    const maxDurationSec = toOptionalFiniteNumber(raw.max_duration_sec);
    const minConfidence = toOptionalFiniteNumber(raw.min_asr_confidence);

    return {
        ...DEFAULT_SPEECH_CONFIG,
        ...raw,
        max_attempts: maxAttempts !== null && maxAttempts > 0 ? Math.floor(maxAttempts) : DEFAULT_SPEECH_CONFIG.max_attempts,
        max_duration_sec:
            maxDurationSec !== null && maxDurationSec > 0 ? Math.floor(maxDurationSec) : DEFAULT_SPEECH_CONFIG.max_duration_sec,
        min_asr_confidence:
            minConfidence !== null && minConfidence >= 0 ? minConfidence : DEFAULT_SPEECH_CONFIG.min_asr_confidence
    };
};

const sanitizeFrontendTranscript = (value = '') => {
    const transcript = String(value).trim();
    if (!transcript) return '';
    return FRONTEND_NOISE_TRANSCRIPT_PATTERNS.some((pattern) => pattern.test(transcript)) ? '' : transcript;
};

const getErrorMessage = (error, fallback) => {
    const message = error?.response?.data?.detail || error?.message;
    return message || fallback;
};

const createEmptyWaveform = () => Array.from({ length: 18 }, () => 0);

export default function useSpeechPractice({ currentQuestion, onTranscriptReady, onResetFeedback, t }) {
    const [isRecording, setIsRecording] = useState(false);
    const [isTranscribing, setIsTranscribing] = useState(false);
    const [speechTranscript, setSpeechTranscript] = useState('');
    const [speechMeta, setSpeechMeta] = useState({});
    const [recordingSeconds, setRecordingSeconds] = useState(0);
    const [recordAttempts, setRecordAttempts] = useState(0);
    const [speechError, setSpeechError] = useState('');
    const [liveWaveform, setLiveWaveform] = useState(createEmptyWaveform);

    const recorderRef = useRef(null);
    const mediaStreamRef = useRef(null);
    const chunksRef = useRef([]);
    const stopTimerRef = useRef(null);
    const elapsedTimerRef = useRef(null);
    const audioContextRef = useRef(null);
    const analyserRef = useRef(null);
    const analyserDataRef = useRef(null);
    const waveformFrameRef = useRef(null);

    const speechMode = isSpeechQuestion(currentQuestion);
    const questionConfig = useMemo(() => getQuestionTypeConfig(currentQuestion), [currentQuestion]);
    const speechConfig = useMemo(() => normalizeSpeechConfig(currentQuestion), [currentQuestion]);
    const speechConfidence = toOptionalFiniteNumber(speechMeta?.confidence);
    const lowConfidence =
        speechConfidence !== null &&
        speechConfidence < speechConfig.min_asr_confidence;

    const clearRecordingTimer = useCallback(() => {
        if (stopTimerRef.current) {
            clearTimeout(stopTimerRef.current);
            stopTimerRef.current = null;
        }
    }, []);

    const clearElapsedTimer = useCallback(() => {
        if (elapsedTimerRef.current) {
            clearInterval(elapsedTimerRef.current);
            elapsedTimerRef.current = null;
        }
    }, []);

    const cleanupMedia = useCallback(() => {
        clearRecordingTimer();
        clearElapsedTimer();
        if (waveformFrameRef.current) {
            cancelAnimationFrame(waveformFrameRef.current);
            waveformFrameRef.current = null;
        }
        if (audioContextRef.current) {
            audioContextRef.current.close().catch(() => {});
            audioContextRef.current = null;
        }
        analyserRef.current = null;
        analyserDataRef.current = null;
        if (mediaStreamRef.current) {
            mediaStreamRef.current.getTracks().forEach((track) => track.stop());
            mediaStreamRef.current = null;
        }
        recorderRef.current = null;
        chunksRef.current = [];
        setLiveWaveform(createEmptyWaveform());
    }, [clearElapsedTimer, clearRecordingTimer]);

    const resetSpeechState = useCallback(() => {
        setIsRecording(false);
        setIsTranscribing(false);
        setSpeechTranscript('');
        setSpeechMeta({});
        setRecordingSeconds(0);
        setRecordAttempts(0);
        setSpeechError('');
        setLiveWaveform(createEmptyWaveform());
    }, []);

    const startLiveWaveform = useCallback((stream) => {
        const AudioContextClass = window.AudioContext || window.webkitAudioContext;
        if (!AudioContextClass) return;

        const audioContext = new AudioContextClass();
        const analyser = audioContext.createAnalyser();
        const source = audioContext.createMediaStreamSource(stream);
        analyser.fftSize = 256;
        analyser.smoothingTimeConstant = 0.82;
        source.connect(analyser);

        const dataArray = new Uint8Array(analyser.frequencyBinCount);
        audioContextRef.current = audioContext;
        analyserRef.current = analyser;
        analyserDataRef.current = dataArray;

        const renderWaveform = () => {
            if (!analyserRef.current || !analyserDataRef.current) return;

            analyserRef.current.getByteTimeDomainData(analyserDataRef.current);
            const sourceData = analyserDataRef.current;
            const barCount = 18;
            const halfCount = Math.ceil(barCount / 2);
            const chunkSize = Math.max(1, Math.floor(sourceData.length / halfCount));
            const halfBars = Array.from({ length: halfCount }, (_, idx) => {
                const start = idx * chunkSize;
                const end = Math.min(start + chunkSize, sourceData.length);
                let sumSquares = 0;
                for (let i = start; i < end; i += 1) {
                    const normalized = (sourceData[i] - 128) / 128;
                    sumSquares += normalized * normalized;
                }
                const rms = end > start ? Math.sqrt(sumSquares / (end - start)) : 0;
                const boosted = Math.min(1, Math.pow(rms * 8.5, 0.68));
                return boosted > 0.02 ? boosted : 0;
            });

            const mirroredBars = Array.from({ length: barCount }, (_, idx) => {
                const mirrorIndex = idx < halfCount ? idx : barCount - idx - 1;
                const base = halfBars[Math.min(mirrorIndex, halfBars.length - 1)] || 0;
                const edgeBoost = 1 - Math.abs((idx - (barCount - 1) / 2) / ((barCount - 1) / 2));
                return Math.min(1, base * (0.82 + edgeBoost * 0.32));
            });

            setLiveWaveform(mirroredBars);
            waveformFrameRef.current = requestAnimationFrame(renderWaveform);
        };

        waveformFrameRef.current = requestAnimationFrame(renderWaveform);
    }, []);

    const handleTranscription = useCallback(async (audioBlob, mimeType) => {
        setIsTranscribing(true);
        setSpeechError('');

        try {
            const result = await transcribeSpeech({
                audioBlob,
                itemId: currentQuestion?.item_id,
                filename: mimeType?.includes('mp4') ? 'speech.mp4' : 'speech.webm',
                language: questionConfig.speechLanguage || 'zh'
            });

            const transcript = sanitizeFrontendTranscript(result?.transcript || '');
            setSpeechTranscript(transcript);
            setSpeechMeta(result || {});
            setRecordAttempts((prev) => prev + 1);
            onTranscriptReady?.(transcript);

            if (!transcript) {
                setSpeechError(t('speech_error_no_valid_input'));
                return;
            }

            const conf = toOptionalFiniteNumber(result?.confidence);
            if (conf !== null && conf < speechConfig.min_asr_confidence) {
                setSpeechError(t('speech_error_low_confidence', { confidence: conf.toFixed(2) }));
            }
        } catch (error) {
            const detail = getErrorMessage(error, t('speech_error_transcribe_failed'));
            if (String(detail || '').toLowerCase().includes('asr transcript is empty')) {
                setSpeechTranscript('');
                onTranscriptReady?.('');
                setSpeechError(t('speech_error_no_valid_input'));
            } else {
                setSpeechError(detail);
            }
        } finally {
            setIsTranscribing(false);
        }
    }, [currentQuestion?.item_id, onTranscriptReady, questionConfig.speechLanguage, speechConfig.min_asr_confidence, t]);

    const handleStartRecording = useCallback(async () => {
        if (!speechMode || isRecording || isTranscribing) return;
        if (!navigator.mediaDevices?.getUserMedia || typeof window.MediaRecorder === 'undefined') {
            setSpeechError(t('speech_error_unsupported_browser'));
            return;
        }

        onResetFeedback?.();
        setSpeechError('');
        setSpeechTranscript('');
        setSpeechMeta({});
        setRecordingSeconds(0);
        setLiveWaveform(createEmptyWaveform());
        onTranscriptReady?.('');

        try {
            const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
            mediaStreamRef.current = stream;
            chunksRef.current = [];
            startLiveWaveform(stream);

            const isTypeSupported =
                typeof window.MediaRecorder.isTypeSupported === 'function'
                    ? window.MediaRecorder.isTypeSupported.bind(window.MediaRecorder)
                    : () => false;
            const mimeType = RECORDER_MIME_TYPES.find((type) => isTypeSupported(type));
            const recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
            recorderRef.current = recorder;

            recorder.ondataavailable = (event) => {
                if (event.data?.size > 0) chunksRef.current.push(event.data);
            };

            recorder.onstop = async () => {
                setIsRecording(false);
                clearRecordingTimer();
                clearElapsedTimer();

                if (mediaStreamRef.current) {
                    mediaStreamRef.current.getTracks().forEach((track) => track.stop());
                    mediaStreamRef.current = null;
                }

                if (!chunksRef.current.length) {
                    setSpeechError(t('speech_error_no_audio'));
                    return;
                }

                const blobType = recorder.mimeType || mimeType || 'audio/webm';
                const audioBlob = new Blob(chunksRef.current, { type: blobType });
                chunksRef.current = [];
                await handleTranscription(audioBlob, blobType);
            };

            recorder.start();
            setIsRecording(true);
            elapsedTimerRef.current = setInterval(() => {
                setRecordingSeconds((prev) => prev + 1);
            }, 1000);

            stopTimerRef.current = setTimeout(() => {
                if (recorder.state === 'recording') {
                    setSpeechError(t('speech_error_max_duration'));
                    recorder.stop();
                }
            }, speechConfig.max_duration_sec * 1000);
        } catch (error) {
            cleanupMedia();
            setIsRecording(false);
            setRecordingSeconds(0);
            setSpeechError(getErrorMessage(error, t('speech_error_mic_unavailable')));
        }
    }, [
        cleanupMedia,
        clearElapsedTimer,
        clearRecordingTimer,
        handleTranscription,
        isRecording,
        isTranscribing,
        onResetFeedback,
        onTranscriptReady,
        speechConfig.max_duration_sec,
        speechMode,
        startLiveWaveform,
        t
    ]);

    const handleStopRecording = useCallback(() => {
        if (!recorderRef.current || recorderRef.current.state !== 'recording') return;
        recorderRef.current.stop();
    }, []);

    useEffect(() => () => cleanupMedia(), [cleanupMedia]);

    return {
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
    };
}
