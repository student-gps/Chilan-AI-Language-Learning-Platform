import React from 'react';
import { AnimatePresence, motion } from 'framer-motion';
import { useTranslation } from 'react-i18next';
import {
    Check,
    ChevronRight,
    Eye,
    EyeOff,
    Loader2,
} from 'lucide-react';

const expandMotion = {
    initial: { opacity: 0, height: 0 },
    animate: { opacity: 1, height: 'auto', transition: { duration: 0.2, ease: 'easeOut' } },
    exit: { opacity: 0, height: 0, transition: { duration: 0.16, ease: 'easeInOut' } },
};

export function SettingsCard({ title, children }) {
    return (
        <section className="rounded-2xl border border-slate-200 bg-white overflow-hidden">
            <header className="border-b border-slate-100 px-6 py-4">
                <h2 className="text-sm font-black tracking-tight text-slate-900">{title}</h2>
            </header>
            <div className="divide-y divide-slate-100">
                {children}
            </div>
        </section>
    );
}

export function SettingRow({ label, value, children }) {
    return (
        <div className="flex flex-wrap items-center justify-between gap-4 px-6 py-4">
            <span className="text-sm font-semibold text-slate-700">{label}</span>
            {children ?? (
                <span className="text-sm font-medium text-slate-500 truncate max-w-full">{value}</span>
            )}
        </div>
    );
}

export function LanguageSelectRow({ label, value, onChange, options }) {
    return (
        <label className="flex flex-wrap items-center justify-between gap-4 px-6 py-4 cursor-pointer">
            <span className="text-sm font-semibold text-slate-700">{label}</span>
            <select
                value={value}
                onChange={(e) => onChange(e.target.value)}
                className="rounded-xl border border-slate-200 bg-slate-50 px-3 py-1.5 text-sm font-medium text-slate-700 outline-none focus:border-blue-300 focus:bg-white max-w-full"
            >
                {options.map((option) => (
                    <option key={option.value} value={option.value}>
                        {option.label}
                    </option>
                ))}
            </select>
        </label>
    );
}

function PasswordInput({ label, value, onChange, visible, onToggleVisible }) {
    return (
        <label className="block">
            <span className="mb-1.5 block text-xs font-bold text-slate-500">{label}</span>
            <div className="relative">
                <input
                    type={visible ? 'text' : 'password'}
                    value={value}
                    onChange={(e) => onChange(e.target.value)}
                    className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2.5 pr-11 text-sm font-medium text-slate-800 outline-none focus:border-blue-300 focus:bg-white"
                />
                <button
                    type="button"
                    onClick={onToggleVisible}
                    aria-label={visible ? 'Hide password' : 'Show password'}
                    className="absolute inset-y-0 right-3 flex items-center text-slate-400 hover:text-blue-600"
                >
                    {visible ? <EyeOff size={16} /> : <Eye size={16} />}
                </button>
            </div>
        </label>
    );
}

function Requirement({ met, text }) {
    return (
        <div className={`flex items-center gap-2 text-xs font-medium ${met ? 'text-emerald-600' : 'text-slate-400'}`}>
            {met ? <Check size={12} strokeWidth={3} /> : <div className="h-2.5 w-2.5 rounded-full border border-slate-300" />}
            {text}
        </div>
    );
}

export function PasswordRow({
    isEditing,
    isSaving,
    currentPassword,
    newPassword,
    confirmPassword,
    passwordChecks,
    passwordError,
    passwordSuccess,
    showCurrentPassword,
    showNewPassword,
    showConfirmPassword,
    onStartEdit,
    onCancel,
    onSave,
    onCurrentPasswordChange,
    onNewPasswordChange,
    onConfirmPasswordChange,
    onToggleCurrentPassword,
    onToggleNewPassword,
    onToggleConfirmPassword,
}) {
    const { t } = useTranslation();

    return (
        <div className="px-6 py-4">
            <div className="flex items-center justify-between gap-4">
                <div>
                    <p className="text-sm font-semibold text-slate-700">{t('settings_password_title')}</p>
                    {!isEditing && passwordSuccess ? (
                        <p className="mt-1 text-xs font-semibold text-emerald-600">{passwordSuccess}</p>
                    ) : null}
                </div>
                {!isEditing ? (
                    <button
                        type="button"
                        onClick={onStartEdit}
                        aria-expanded={isEditing}
                        className="shrink-0 rounded-xl border border-slate-200 px-3 py-1.5 text-xs font-bold text-slate-600 hover:border-blue-200 hover:bg-blue-50 hover:text-blue-600 transition-colors"
                    >
                        {t('common_edit')}
                    </button>
                ) : null}
            </div>

            <AnimatePresence initial={false}>
                {isEditing ? (
                    <motion.div {...expandMotion} className="overflow-hidden">
                        <div className="mt-4 space-y-3">
                            <p className="text-xs text-slate-500">{t('settings_password_desc')}</p>
                            <PasswordInput
                                label={t('settings_current_password')}
                                value={currentPassword}
                                onChange={onCurrentPasswordChange}
                                visible={showCurrentPassword}
                                onToggleVisible={onToggleCurrentPassword}
                            />
                            <PasswordInput
                                label={t('settings_new_password')}
                                value={newPassword}
                                onChange={onNewPasswordChange}
                                visible={showNewPassword}
                                onToggleVisible={onToggleNewPassword}
                            />
                            <PasswordInput
                                label={t('settings_confirm_new_password')}
                                value={confirmPassword}
                                onChange={onConfirmPasswordChange}
                                visible={showConfirmPassword}
                                onToggleVisible={onToggleConfirmPassword}
                            />

                            <div className="grid grid-cols-1 gap-2 rounded-xl bg-slate-50 px-4 py-3 sm:grid-cols-2">
                                <Requirement met={passwordChecks.length} text={t('settings_pw_req_length')} />
                                <Requirement met={passwordChecks.letter} text={t('settings_pw_req_letter')} />
                                <Requirement met={passwordChecks.number} text={t('settings_pw_req_number')} />
                                <Requirement met={passwordChecks.special} text={t('settings_pw_req_special')} />
                                <Requirement met={passwordChecks.noSpace} text={t('settings_pw_req_no_space')} />
                                <Requirement met={passwordChecks.match} text={t('settings_pw_req_match')} />
                                <Requirement met={passwordChecks.different} text={t('settings_pw_req_different')} />
                            </div>

                            {passwordError ? <p className="text-xs font-semibold text-red-600">{passwordError}</p> : null}

                            <div className="flex items-center justify-end gap-2 pt-1">
                                <button
                                    type="button"
                                    onClick={onCancel}
                                    className="rounded-xl border border-slate-200 px-3.5 py-2 text-xs font-bold text-slate-600 hover:bg-slate-50 transition-colors"
                                >
                                    {t('common_cancel')}
                                </button>
                                <button
                                    type="button"
                                    onClick={onSave}
                                    disabled={isSaving}
                                    className="rounded-xl bg-slate-900 px-3.5 py-2 text-xs font-bold text-white hover:bg-blue-600 transition-colors disabled:bg-slate-300"
                                >
                                    {isSaving ? <Loader2 size={14} className="animate-spin" /> : t('settings_save_new_password')}
                                </button>
                            </div>
                        </div>
                    </motion.div>
                ) : null}
            </AnimatePresence>
        </div>
    );
}

export function ProviderPasswordRow({ provider }) {
    const { t } = useTranslation();
    const providerName = provider === 'google' ? 'Google' : 'Apple';

    return (
        <div className="px-6 py-4">
            <p className="text-sm font-semibold text-slate-700">{t('settings_password_title')}</p>
            <p className="mt-1 text-xs text-slate-500">
                {t('settings_provider_password_desc', { provider: providerName })}
            </p>
        </div>
    );
}

function SecurityLogItem({ log }) {
    const { t, i18n } = useTranslation();
    const providerMap = {
        password: t('settings_provider_password'),
        google: 'Google',
        apple: 'Apple',
    };

    const timeLabel = log.login_time
        ? new Date(log.login_time).toLocaleString(i18n.language || undefined, {
            year: 'numeric',
            month: '2-digit',
            day: '2-digit',
            hour: '2-digit',
            minute: '2-digit',
        })
        : t('settings_unknown_time');

    const statusLabel = log.status === 'success' ? t('settings_status_success') : log.status || t('settings_status_success');

    return (
        <div className="rounded-xl bg-slate-50 px-4 py-3 text-xs">
            <div className="flex items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                    <span className="font-bold text-slate-800">{providerMap[log.login_provider] || log.login_provider}</span>
                    <span className="text-slate-400">{timeLabel}</span>
                </div>
                <span className="rounded-full bg-emerald-50 px-2.5 py-0.5 font-bold text-emerald-700">
                    {statusLabel}
                </span>
            </div>
            <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-0.5 text-slate-500">
                <span>{t('settings_device_label')}: {log.device_info || t('settings_unknown_device')}</span>
                <span>IP: {log.ip_address || t('settings_unknown_ip')}</span>
            </div>
        </div>
    );
}

export function SecurityLogRow({ isOpen, isLoading, logs, error, onToggle, onRefresh }) {
    const { t } = useTranslation();

    return (
        <div className="px-6 py-4">
            <div className="flex items-center justify-between gap-4">
                <span className="text-sm font-semibold text-slate-700">{t('settings_security_log_title')}</span>
                <button
                    type="button"
                    onClick={onToggle}
                    aria-expanded={isOpen}
                    className="shrink-0 inline-flex items-center gap-1 rounded-xl border border-slate-200 px-3 py-1.5 text-xs font-bold text-slate-600 hover:border-blue-200 hover:bg-blue-50 hover:text-blue-600 transition-colors"
                >
                    {isOpen ? t('knowledge_hide') : t('settings_view')}
                    <ChevronRight size={14} className={`transition-transform ${isOpen ? 'rotate-90' : ''}`} />
                </button>
            </div>

            <AnimatePresence initial={false}>
                {isOpen ? (
                    <motion.div {...expandMotion} className="overflow-hidden">
                        <div className="mt-3 space-y-2.5">
                            <div className="flex justify-end">
                                <button
                                    type="button"
                                    onClick={onRefresh}
                                    className="rounded-lg px-2.5 py-1 text-xs font-bold text-slate-500 hover:bg-slate-100 hover:text-slate-700 transition-colors"
                                >
                                    {t('settings_refresh_logs')}
                                </button>
                            </div>
                            {isLoading ? (
                                <div className="flex items-center justify-center gap-2 rounded-xl bg-slate-50 px-4 py-5 text-xs font-semibold text-slate-400">
                                    <Loader2 size={14} className="animate-spin" />
                                    {t('settings_loading')}
                                </div>
                            ) : null}
                            {error ? (
                                <div className="rounded-xl bg-red-50 px-4 py-3 text-xs font-semibold text-red-600">
                                    {error}
                                </div>
                            ) : null}
                            {!isLoading && !error && logs.length === 0 ? (
                                <div className="rounded-xl bg-slate-50 px-4 py-5 text-center text-xs font-medium text-slate-400">
                                    {t('settings_no_login_logs')}
                                </div>
                            ) : null}
                            {!isLoading && !error && logs.length > 0 ? (
                                <div className="space-y-2">
                                    {logs.map((log) => (
                                        <SecurityLogItem key={log.log_id} log={log} />
                                    ))}
                                </div>
                            ) : null}
                        </div>
                    </motion.div>
                ) : null}
            </AnimatePresence>
        </div>
    );
}

export function DeleteAccountRow({
    provider,
    isOpen,
    isDeleting,
    confirmText,
    password,
    error,
    success,
    showPassword,
    onToggle,
    onConfirmTextChange,
    onPasswordChange,
    onTogglePassword,
    onDelete,
}) {
    const { t } = useTranslation();

    return (
        <div className="px-6 py-4">
            <div className="flex items-center justify-between gap-4">
                <span className="text-sm font-semibold text-red-600">{t('settings_delete_account_title')}</span>
                <button
                    type="button"
                    onClick={onToggle}
                    aria-expanded={isOpen}
                    className="shrink-0 rounded-xl border border-red-200 px-3 py-1.5 text-xs font-bold text-red-600 hover:bg-red-50 transition-colors"
                >
                    {isOpen ? t('knowledge_hide') : t('settings_delete')}
                </button>
            </div>

            <AnimatePresence initial={false}>
                {isOpen ? (
                    <motion.div {...expandMotion} className="overflow-hidden">
                        <div className="mt-4 space-y-3 rounded-xl border border-red-100 bg-red-50/50 p-4">
                            <p className="text-xs leading-relaxed text-slate-600">
                                {t('settings_delete_confirm_desc_prefix')} <span className="font-black text-slate-800">DELETE</span> {t('settings_delete_confirm_desc_suffix')}
                            </p>
                            <label className="block">
                                <span className="mb-1.5 block text-xs font-bold text-red-500">
                                    {t('settings_confirm_text')}
                                </span>
                                <input
                                    value={confirmText}
                                    onChange={(e) => onConfirmTextChange(e.target.value)}
                                    className="w-full rounded-xl border border-red-200 bg-white px-3.5 py-2 text-sm font-medium text-slate-800 outline-none focus:border-red-300"
                                    placeholder="DELETE"
                                />
                            </label>
                            {provider === 'password' ? (
                                <label className="block">
                                    <span className="mb-1.5 block text-xs font-bold text-red-500">
                                        {t('settings_current_password')}
                                    </span>
                                    <div className="relative">
                                        <input
                                            type={showPassword ? 'text' : 'password'}
                                            value={password}
                                            onChange={(e) => onPasswordChange(e.target.value)}
                                            className="w-full rounded-xl border border-red-200 bg-white px-3.5 py-2 pr-11 text-sm font-medium text-slate-800 outline-none focus:border-red-300"
                                        />
                                        <button
                                            type="button"
                                            onClick={onTogglePassword}
                                            aria-label={showPassword ? 'Hide password' : 'Show password'}
                                            className="absolute inset-y-0 right-3 flex items-center text-slate-400 hover:text-red-500"
                                        >
                                            {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
                                        </button>
                                    </div>
                                </label>
                            ) : null}
                            {success ? <p className="text-xs font-semibold text-emerald-600">{success}</p> : null}
                            {error ? <p className="text-xs font-semibold text-red-600">{error}</p> : null}
                            <div className="flex justify-end">
                                <button
                                    type="button"
                                    onClick={onDelete}
                                    disabled={isDeleting}
                                    className="rounded-xl bg-red-600 px-3.5 py-2 text-xs font-bold text-white hover:bg-red-700 transition-colors disabled:bg-red-300"
                                >
                                    {isDeleting ? <Loader2 size={14} className="animate-spin" /> : t('settings_confirm_delete')}
                                </button>
                            </div>
                        </div>
                    </motion.div>
                ) : null}
            </AnimatePresence>
        </div>
    );
}
