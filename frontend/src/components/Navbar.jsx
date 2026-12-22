import React, { useState, useEffect, useMemo, useRef } from 'react';
import { Link, useNavigate, useLocation } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { motion, AnimatePresence } from 'framer-motion';
import {
    User, Globe, ChevronDown, CheckCircle2, Search,
    LogOut, Settings, LayoutDashboard, GraduationCap, CreditCard
} from 'lucide-react';
import { clearAuthStorage, getAuthState } from '../utils/authStorage';
import {
    getUiLanguageDisplayName,
    getUiLanguageOption,
    getUiLanguageSearchTerms,
    UI_LANGUAGE_OPTIONS,
} from '../utils/languageOptions';
import { useQueryClient } from '@tanstack/react-query';
import { coursesQuery, myCoursesQuery, classroomStatsQuery } from '../api/queries';

const languages = UI_LANGUAGE_OPTIONS;

const normalizeLanguageSearch = (value) => value
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase();

export default function Navbar() {
    const { t, i18n } = useTranslation();
    const navigate = useNavigate();
    const location = useLocation();
    const queryClient = useQueryClient();

    const [isLangOpen, setIsLangOpen] = useState(false);
    const [languageQuery, setLanguageQuery] = useState('');
    const [isLoggedIn, setIsLoggedIn] = useState(false);
    const [isUserMenuOpen, setIsUserMenuOpen] = useState(false);
    const [userEmail, setUserEmail] = useState('');
    const [userId, setUserId] = useState(null);

    const langRef = useRef(null);
    const languageButtonRef = useRef(null);
    const languageSearchRef = useRef(null);
    const userRef = useRef(null);
    const userButtonRef = useRef(null);

    useEffect(() => {
        const authState = getAuthState();
        setIsLoggedIn(authState.isLoggedIn);
        setUserEmail(authState.userEmail || '');
        setUserId(authState.userId || null);
        setIsLangOpen(false);
        setLanguageQuery('');
        setIsUserMenuOpen(false);
    }, [location]);

    useEffect(() => {
        if (!isLangOpen) return;
        setLanguageQuery('');
        languageSearchRef.current?.focus();
    }, [isLangOpen]);

    useEffect(() => {
        const handleClickOutside = (event) => {
            if (langRef.current && !langRef.current.contains(event.target)) {
                setIsLangOpen(false);
                setLanguageQuery('');
            }
            if (userRef.current && !userRef.current.contains(event.target)) setIsUserMenuOpen(false);
        };
        document.addEventListener('mousedown', handleClickOutside);
        return () => document.removeEventListener('mousedown', handleClickOutside);
    }, []);

    // 悬停教室入口时预加载数据，让用户点进去时感觉近乎瞬间
    const handleClassroomPrefetch = () => {
        if (!userId) return;
        queryClient.prefetchQuery(classroomStatsQuery(userId));
        queryClient.prefetchQuery(myCoursesQuery(userId));
        queryClient.prefetchQuery(coursesQuery());
    };

    const handleLogout = () => {
        clearAuthStorage();
        queryClient.clear();
        setIsUserMenuOpen(false);
        setIsLoggedIn(false);
        setUserEmail('');
        setUserId(null);
        navigate('/');
    };

    const currentLang = getUiLanguageOption(i18n.language);
    const normalizedLanguageQuery = useMemo(
        () => normalizeLanguageSearch(languageQuery.trim()),
        [languageQuery],
    );
    const filteredLanguages = useMemo(() => {
        if (!normalizedLanguageQuery) return languages;

        return languages.filter((item) => getUiLanguageSearchTerms(item.locale, i18n.resolvedLanguage)
            .some((value) => normalizeLanguageSearch(value).includes(normalizedLanguageQuery)));
    }, [i18n.resolvedLanguage, normalizedLanguageQuery]);

    const closeLanguageMenu = ({ restoreFocus = false } = {}) => {
        setIsLangOpen(false);
        setLanguageQuery('');
        if (restoreFocus) languageButtonRef.current?.focus();
    };

    const handleLanguageChange = (languageCode) => {
        i18n.changeLanguage(getUiLanguageOption(languageCode).locale);
        closeLanguageMenu({ restoreFocus: true });
    };

    useEffect(() => {
        const handleMenuKeyDown = (event) => {
            if (event.key !== 'Escape') return;
            if (isLangOpen) {
                event.preventDefault();
                setIsLangOpen(false);
                setLanguageQuery('');
                languageButtonRef.current?.focus();
                return;
            }
            if (isUserMenuOpen) {
                event.preventDefault();
                setIsUserMenuOpen(false);
                userButtonRef.current?.focus();
            }
        };

        document.addEventListener('keydown', handleMenuKeyDown);
        return () => document.removeEventListener('keydown', handleMenuKeyDown);
    }, [isLangOpen, isUserMenuOpen]);

    // 🌟 核心：引入统一的动画变体配置
    const staggerContainer = {
        hidden: { opacity: 0 },
        show: { opacity: 1, transition: { staggerChildren: 0.1 } }
    };

    const fadeInUp = {
        hidden: { opacity: 0, y: -10 },
        show: { opacity: 1, y: 0, transition: { type: "spring", stiffness: 120, damping: 20 } }
    };

    return (
        <nav className="flex items-center justify-between px-8 py-4 bg-white/80 backdrop-blur-md fixed top-0 left-0 w-full z-50 border-b border-slate-100">
            {/* Logo 部分 */}
            <Link to="/" className="text-2xl font-black text-blue-600 tracking-tighter flex items-center gap-2 group">
                <div className="w-8 h-8 bg-blue-600 rounded-lg flex items-center justify-center text-white text-sm shadow-lg shadow-blue-200 group-hover:scale-110 transition-transform">C</div>
                CHILAN <span className="text-slate-400 font-light text-xl italic font-serif">LRS</span>
            </Link>

            <motion.div 
                variants={staggerContainer}
                initial="hidden"
                animate="show"
                className="flex items-center gap-4 md:gap-6"
            >
                {/* --- 语言选择模块 --- */}
                {/* 🌟 给子元素加上 variants={fadeInUp} */}
                <motion.div variants={fadeInUp} className="relative" ref={langRef}>
                    <button
                        ref={languageButtonRef}
                        type="button"
                        onClick={() => setIsLangOpen((isOpen) => !isOpen)}
                        className="flex items-center gap-2 px-3 py-2 rounded-xl hover:bg-slate-100 transition-all text-slate-600 font-bold text-sm"
                        aria-label="Change interface language"
                        aria-haspopup="dialog"
                        aria-expanded={isLangOpen}
                        aria-controls="interface-language-menu"
                    >
                        <Globe size={18} className="text-blue-500" />
                        <span className="text-lg leading-none">{currentLang.flag}</span>
                        <ChevronDown size={14} className={`transition-transform duration-300 ${isLangOpen ? 'rotate-180' : ''}`} />
                    </button>

                    <AnimatePresence>
                        {isLangOpen && (
                            <motion.div
                                id="interface-language-menu"
                                role="dialog"
                                aria-label="Change interface language"
                                initial={{ opacity: 0, y: 10, scale: 0.95 }}
                                animate={{ opacity: 1, y: 0, scale: 1 }}
                                exit={{ opacity: 0, y: 10, scale: 0.95 }}
                                className="absolute right-0 mt-2 w-[min(22rem,calc(100vw-2rem))] overflow-hidden rounded-2xl border border-slate-100 bg-white shadow-2xl z-50 origin-top-right"
                            >
                                <div className="border-b border-slate-100 px-4 pb-3 pt-4">
                                    <p className="mb-3 text-[10px] font-black uppercase tracking-[0.18em] text-slate-400">Interface language</p>
                                    <label className="relative block">
                                        <span className="sr-only">Search languages</span>
                                        <Search size={16} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                                        <input
                                            ref={languageSearchRef}
                                            type="search"
                                            value={languageQuery}
                                            onChange={(event) => setLanguageQuery(event.target.value)}
                                            placeholder="Search languages"
                                            className="w-full rounded-xl border border-slate-200 bg-slate-50 py-2.5 pl-10 pr-3 text-sm font-medium text-slate-700 outline-none transition focus:border-blue-300 focus:bg-white focus:ring-4 focus:ring-blue-100"
                                        />
                                    </label>
                                </div>

                                <div className="max-h-[min(24rem,calc(100vh-11rem))] overflow-y-auto overscroll-contain p-2" role="listbox" aria-label="Available interface languages">
                                    {filteredLanguages.length > 0 ? filteredLanguages.map((item) => {
                                        const isActive = currentLang.locale === item.locale;
                                        const displayName = getUiLanguageDisplayName(item.locale, i18n.resolvedLanguage);
                                        return (
                                            <button
                                                key={item.locale}
                                                type="button"
                                                role="option"
                                                onClick={() => handleLanguageChange(item.locale)}
                                                aria-selected={isActive}
                                                className={`w-full flex items-center gap-3 rounded-xl px-3 py-2.5 text-left text-sm font-medium transition-colors hover:bg-blue-50 ${isActive ? 'bg-blue-50/70 text-blue-600' : 'text-slate-600'}`}
                                            >
                                                <span className="text-xl leading-none" aria-hidden="true">{item.flag}</span>
                                                <span className="min-w-0 flex-1">
                                                    <span className="block truncate font-bold">{item.nativeName}</span>
                                                    <span className="block truncate text-[11px] font-semibold text-slate-400">{displayName} · {item.locale.toUpperCase()}</span>
                                                </span>
                                                {isActive && <CheckCircle2 size={16} className="shrink-0" aria-hidden="true" />}
                                            </button>
                                        );
                                    }) : (
                                        <div className="px-4 py-8 text-center">
                                            <p className="text-sm font-bold text-slate-600">No languages found</p>
                                            <p className="mt-1 text-xs font-medium text-slate-400">Try a language name or code.</p>
                                        </div>
                                    )}
                                </div>
                            </motion.div>
                        )}
                    </AnimatePresence>
                </motion.div>

                {/* --- 账户/登录模块 --- */}
                {isLoggedIn ? (
                    <motion.div variants={fadeInUp} className="relative" ref={userRef}>
                        <button
                            ref={userButtonRef}
                            type="button"
                            onClick={() => setIsUserMenuOpen((isOpen) => !isOpen)}
                            aria-haspopup="menu"
                            aria-expanded={isUserMenuOpen}
                            aria-controls="profile-menu"
                            className="flex items-center gap-2.5 pl-3 pr-2 py-1.5 bg-slate-50 hover:bg-white rounded-xl transition-all border border-slate-200 shadow-sm group"
                        >
                            <span className="text-sm font-bold text-slate-700 px-0.5 hidden sm:inline">{t('nav_profile')}</span>
                            <div className="w-8 h-8 bg-slate-900 group-hover:bg-blue-600 rounded-lg flex items-center justify-center text-white transition-colors">
                                <User size={16} />
                            </div>
                        </button>

                        <AnimatePresence>
                            {isUserMenuOpen && (
                                <motion.div
                                    id="profile-menu"
                                    role="menu"
                                    initial={{ opacity: 0, y: 8, scale: 0.96 }}
                                    animate={{ opacity: 1, y: 0, scale: 1 }}
                                    exit={{ opacity: 0, y: 8, scale: 0.96 }}
                                    transition={{ duration: 0.15 }}
                                    className="absolute right-0 mt-2 w-60 bg-white border border-slate-200 rounded-2xl shadow-xl py-1.5 z-50 overflow-hidden origin-top-right"
                                >
                                    <div className="px-4 py-3 mb-1 border-b border-slate-100">
                                        <p className="text-[11px] font-bold text-slate-400">{t('nav_account_title')}</p>
                                        {userEmail ? (
                                            <p className="mt-0.5 text-sm font-bold text-slate-800 truncate">{userEmail}</p>
                                        ) : null}
                                    </div>

                                    <Link
                                        to="/classroom"
                                        role="menuitem"
                                        onMouseEnter={handleClassroomPrefetch}
                                        className="flex items-center gap-3 px-4 py-2.5 text-sm font-semibold text-slate-700 hover:bg-slate-50 hover:text-blue-600 transition-colors"
                                    >
                                        <GraduationCap size={17} className="text-slate-400" /> {t('classroom_title')}
                                    </Link>

                                    <Link
                                        to="/overview"
                                        role="menuitem"
                                        className="flex items-center gap-3 px-4 py-2.5 text-sm font-semibold text-slate-700 hover:bg-slate-50 hover:text-blue-600 transition-colors"
                                    >
                                        <LayoutDashboard size={17} className="text-slate-400" /> {t('nav_overview')}
                                    </Link>

                                    <Link
                                        to="/settings"
                                        role="menuitem"
                                        className="flex items-center gap-3 px-4 py-2.5 text-sm font-semibold text-slate-700 hover:bg-slate-50 hover:text-blue-600 transition-colors"
                                    >
                                        <Settings size={17} className="text-slate-400" /> {t('nav_settings')}
                                    </Link>

                                    <Link
                                        to="/pricing"
                                        role="menuitem"
                                        className="flex items-center gap-3 px-4 py-2.5 text-sm font-semibold text-slate-700 hover:bg-slate-50 hover:text-blue-600 transition-colors"
                                    >
                                        <CreditCard size={17} className="text-slate-400" /> {t('nav_billing')}
                                    </Link>

                                    <div className="h-px bg-slate-100 my-1.5 mx-3"></div>

                                    <button
                                        type="button"
                                        role="menuitem"
                                        onClick={handleLogout}
                                        className="w-full flex items-center gap-3 px-4 py-2.5 text-sm font-semibold text-red-600 hover:bg-red-50 transition-colors text-left"
                                    >
                                        <LogOut size={17} /> {t('nav_logout')}
                                    </button>
                                </motion.div>
                            )}
                        </AnimatePresence>
                    </motion.div>
                ) : (
                    // 🌟 给子元素加上 variants={fadeInUp}
                    <motion.div variants={fadeInUp}>
                        <Link to="/auth" className="group flex items-center gap-2 px-6 py-2.5 bg-slate-900 text-white rounded-xl font-bold hover:bg-blue-600 shadow-xl shadow-slate-200 transition-all active:scale-95">
                            <User size={18} className="text-slate-400 group-hover:text-white" />
                            <span>{t('nav_auth')}</span>
                        </Link>
                    </motion.div>
                )}
            </motion.div>
        </nav>
    );
}
