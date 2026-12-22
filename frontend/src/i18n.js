import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';
import enTranslation from './locales/en.json';
import { normalizeUiLocale, UI_SUPPORTED_LOCALES } from './utils/languageOptions';

const LOCALE_LOADERS = {
  'zh-Hans': () => import('./locales/zh-Hans.json'),
  ja: () => import('./locales/ja.json'),
  fr: () => import('./locales/fr.json'),
  de: () => import('./locales/de.json'),
  ko: () => import('./locales/ko.json'),
  es: () => import('./locales/es.json'),
  vi: () => import('./locales/vi.json'),
  pt: () => import('./locales/pt.json'),
  ar: () => import('./locales/ar.json'),
  th: () => import('./locales/th.json'),
  ru: () => import('./locales/ru.json'),
  id: () => import('./locales/id.json'),
  ms: () => import('./locales/ms.json'),
  it: () => import('./locales/it.json'),
  hi: () => import('./locales/hi.json'),
};

const LOCALE_ALIASES = {
  'zh-Hans': ['zh'],
  ja: ['jp'],
};

const loadedLocales = new Set(['en']);
const pendingLoads = new Map();

function readPersistedUiLocale() {
  if (typeof localStorage === 'undefined') return normalizeUiLocale(null);
  return normalizeUiLocale(localStorage.getItem('chilan_interface_language'));
}

function persistUiLocale(locale) {
  if (typeof localStorage === 'undefined') return;
  localStorage.setItem('chilan_interface_language', normalizeUiLocale(locale));
}

export async function ensureLocaleLoaded(rawLocale) {
  const canonical = normalizeUiLocale(rawLocale);
  if (loadedLocales.has(canonical)) return canonical;

  const loader = LOCALE_LOADERS[canonical];
  if (!loader) return 'en';

  if (!pendingLoads.has(canonical)) {
    const loadPromise = loader()
      .then((module) => {
        const bundle = module?.default || module || {};
        i18n.addResourceBundle(canonical, 'translation', bundle, true, true);
        for (const alias of LOCALE_ALIASES[canonical] || []) {
          i18n.addResourceBundle(alias, 'translation', bundle, true, true);
        }
        loadedLocales.add(canonical);
        return canonical;
      })
      .finally(() => {
        pendingLoads.delete(canonical);
      });
    pendingLoads.set(canonical, loadPromise);
  }

  return pendingLoads.get(canonical);
}

const persistedUiLocale = readPersistedUiLocale();
persistUiLocale(persistedUiLocale);

i18n
  .use(initReactI18next)
  .init({
    resources: {
      en: { translation: enTranslation },
    },
    lng: persistedUiLocale,
    supportedLngs: UI_SUPPORTED_LOCALES,
    nonExplicitSupportedLngs: false,
    fallbackLng: {
      'zh-Hans': ['zh', 'en'],
      ja: ['jp', 'en'],
      default: ['en'],
    },
    interpolation: { escapeValue: false },
  });

const originalChangeLanguage = i18n.changeLanguage.bind(i18n);
i18n.changeLanguage = async (lng, callback) => {
  const canonical = normalizeUiLocale(lng);
  await ensureLocaleLoaded(canonical);
  return originalChangeLanguage(canonical, callback);
};

i18n.on('languageChanged', (lng) => {
  persistUiLocale(lng);
});

export async function initI18n() {
  const canonical = await ensureLocaleLoaded(persistedUiLocale);
  await originalChangeLanguage(canonical);
  return i18n;
}

export default i18n;
