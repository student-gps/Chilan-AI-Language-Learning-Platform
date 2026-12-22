import axios from 'axios';
import { clearAuthStorage, getValidToken } from '../utils/authStorage';
import { normalizeUiLocale } from '../utils/languageOptions';

const INTERFACE_LANGUAGE_HEADER = 'X-Chilan-Interface-Language';

const getInterfaceLanguage = () => {
  try {
    return normalizeUiLocale(localStorage.getItem('chilan_interface_language'));
  } catch {
    return normalizeUiLocale();
  }
};

const apiClient = axios.create({
  baseURL: import.meta.env.VITE_APP_API_BASE_URL,
  headers: { 'Content-Type': 'application/json' },
});

apiClient.interceptors.request.use((config) => {
  const lang = getInterfaceLanguage();
  const token = getValidToken();
  if (config.headers?.set) {
    config.headers.set(INTERFACE_LANGUAGE_HEADER, lang);
    if (token) config.headers.set('Authorization', `Bearer ${token}`);
  } else {
    config.headers = {
      ...(config.headers || {}),
      [INTERFACE_LANGUAGE_HEADER]: lang,
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    };
  }
  return config;
});

const PUBLIC_AUTH_PATHS = [
  '/auth/login',
  '/auth/signup',
  '/auth/verify',
  '/auth/forgot-password',
  '/auth/reset-password',
  '/auth/google',
  '/auth/apple',
];

// 全局 401 拦截：token 失效时自动清除本地状态并跳转登录
// 仅排除公开的登录/注册接口，避免认证流程本身的 401 触发循环跳转，
// 而受保护的 /auth/profile/* 等接口返回 401 时仍能正确跳转登录页
apiClient.interceptors.response.use(
  (response) => response,
  (error) => {
    const url = String(error.config?.url || '');
    const isPublicAuthCall = PUBLIC_AUTH_PATHS.some((path) => url.includes(path));
    if (error.response?.status === 401 && !isPublicAuthCall) {
      clearAuthStorage();
      window.location.href = '/auth';
    }
    if (error.response?.status === 402 && typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('chilan:paywall', {
        detail: error.response?.data?.detail || null,
      }));
    }
    return Promise.reject(error);
  }
);

export const evaluateStudyAnswer = (payload) => apiClient.post('/study/evaluate', payload);

export const startBillingCheckout = (currency = null) => apiClient
  .post('/billing/checkout', currency ? { currency } : {})
  .then((res) => res.data);

export const openBillingPortal = () => apiClient.post('/billing/portal').then((res) => res.data);

export const renewLessonAudioUrl = ({ courseId, lessonId, assetRef }) => apiClient.post(
  '/study/media/audio-url',
  {
    course_id: Number(courseId),
    lesson_id: Number(lessonId),
    asset_ref: assetRef,
  },
).then((response) => response.data);

export const transcribeSpeech = async ({ audioBlob, itemId, filename = 'speech.webm', language = 'zh', prompt = '' }) => {
    const formData = new FormData();
    formData.append('audio', audioBlob, filename);
    formData.append('item_id', String(itemId));
    formData.append('language', language);
    if (prompt) formData.append('prompt', prompt);

    const res = await apiClient.post('/study/speech/transcribe', formData, {
        headers: { 'Content-Type': 'multipart/form-data' }
    });

    return res.data?.data || null;
};

export default apiClient;
