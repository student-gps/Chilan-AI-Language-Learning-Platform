import React from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { LogOut } from 'lucide-react';
import { clearAuthStorage, getAuthState } from '../../utils/authStorage';
import { billingStatusQuery } from '../../api/queries';
import { formatCountdownText, useRemainingCountdown } from '../../components/SubscriptionStatusBar';
import {
    getUiLanguageOption,
    getUiLanguageSelectOptions,
} from '../../utils/languageOptions';
import {
    DeleteAccountRow,
    LanguageSelectRow,
    PasswordRow,
    ProviderPasswordRow,
    SecurityLogRow,
    SettingRow,
    SettingsCard,
} from './components/PersonalSettingSections';
import usePasswordSettings from './hooks/usePasswordSettings';
import useProfileSection from './hooks/useProfileSection';
import useSecuritySection from './hooks/useSecuritySection';
import useDeleteSection from './hooks/useDeleteSection';

export default function Personal_Setting() {
    const { t, i18n } = useTranslation();
    const navigate = useNavigate();
    const queryClient = useQueryClient();
    const { userId, userEmail } = getAuthState();

    const {
        data: billingStatus,
        isLoading: isBillingLoading,
    } = useQuery(billingStatusQuery(Boolean(userId), userId));
    const billingTargetIso = billingStatus?.access_expires_at
        || (billingStatus?.is_subscribed ? billingStatus?.current_period_end : billingStatus?.trial_ends_at)
        || null;
    const billingCountdown = useRemainingCountdown(billingTargetIso);
    const billingCountdownText = formatCountdownText(billingCountdown, t('billing_day_short'));

    const {
        profile,
        isProfileLoading,
    } = useProfileSection(userId, userEmail);

    const {
        isSecurityOpen,
        securityLogs,
        isSecurityLoading,
        securityError,
        handleToggleSecurity,
        loadSecurityLogs,
    } = useSecuritySection(userId);

    const {
        isDeleteOpen,
        deleteConfirmText,
        setDeleteConfirmText,
        deletePassword,
        setDeletePassword,
        showDeletePassword,
        setShowDeletePassword,
        deleteError,
        deleteSuccess,
        isDeletingAccount,
        handleToggleDelete,
        handleDeleteAccount,
    } = useDeleteSection(userId, profile.loginProvider);

    const {
        confirmPassword,
        currentPassword,
        handleCancelEditingPassword,
        handleSavePassword,
        handleStartEditingPassword,
        isEditingPassword,
        isSavingPassword,
        newPassword,
        passwordChecks,
        passwordError,
        passwordSuccess,
        setConfirmPassword,
        setCurrentPassword,
        setNewPassword,
        showConfirmPassword,
        showCurrentPassword,
        showNewPassword,
        toggleConfirmPassword,
        toggleCurrentPassword,
        toggleNewPassword,
    } = usePasswordSettings(userId);

    const interfaceLang = getUiLanguageOption(i18n.language).locale;

    const handleLogout = () => {
        clearAuthStorage();
        queryClient.clear();
        navigate('/');
    };

    const billingSummaryText = isBillingLoading
        ? t('settings_loading')
        : !billingStatus
            ? t('billing_plan_name')
            : billingStatus.is_subscribed
                ? (billingCountdownText
                    ? `${t('billing_balance_label')} ${billingCountdownText}`
                    : t('billing_status_subscribed'))
                : billingStatus.is_trial_active
                    ? (billingCountdownText
                        ? `${t('billing_trial_countdown_label')} ${billingCountdownText}`
                        : t('billing_status_trialing', { days: billingStatus.trial_days_remaining }))
                    : t('billing_status_expired');

    return (
        <main className="min-h-screen bg-slate-50 pt-24 pb-20">
            <div className="mx-auto max-w-2xl px-6">
                <h1 className="mb-6 text-2xl font-black tracking-tight text-slate-900">
                    {t('settings_title')}
                </h1>

                <div className="space-y-6">
                    <SettingsCard title={t('nav_account_title')}>
                        <SettingRow
                            label={t('settings_email')}
                            value={isProfileLoading && !profile.email ? t('settings_loading') : (profile.email || t('settings_no_email'))}
                        />
                        <LanguageSelectRow
                            label={t('settings_interface_language')}
                            value={interfaceLang}
                            onChange={(value) => i18n.changeLanguage(value)}
                            options={getUiLanguageSelectOptions(i18n.resolvedLanguage)}
                        />
                    </SettingsCard>

                    <SettingsCard title={t('billing_settings_title')}>
                        <div className="flex flex-wrap items-center justify-between gap-4 px-6 py-4">
                            <div className="space-y-0.5">
                                <p className="text-sm font-semibold text-slate-800 tabular-nums">
                                    {billingSummaryText}
                                </p>
                                {billingStatus ? (
                                    <p className="text-xs text-slate-400">
                                        {t('billing_plan_name')} · {`${billingStatus.amount_label || '€12'} / ${t('billing_year')}`}
                                        {billingStatus.is_subscribed && billingStatus.current_period_end && (
                                            <> · {billingStatus.cancel_at_period_end
                                                ? t('billing_ends_on', { date: new Date(billingStatus.current_period_end).toLocaleDateString(i18n.resolvedLanguage || undefined) })
                                                : t('billing_renews_on', { date: new Date(billingStatus.current_period_end).toLocaleDateString(i18n.resolvedLanguage || undefined) })}</>
                                        )}
                                    </p>
                                ) : !isBillingLoading ? (
                                    <p className="text-xs text-slate-400">
                                        {`€12 / ${t('billing_year')}`}
                                    </p>
                                ) : null}
                            </div>
                            <Link
                                to="/pricing"
                                className="shrink-0 rounded-xl bg-slate-900 px-4 py-2 text-xs font-bold text-white transition hover:bg-blue-600"
                            >
                                {billingStatus?.is_subscribed ? t('billing_manage_cta') : t('billing_subscribe_cta')}
                            </Link>
                        </div>
                    </SettingsCard>

                    <SettingsCard title={t('settings_account_security')}>
                        {profile.loginProvider === 'password' ? (
                            <PasswordRow
                                isEditing={isEditingPassword}
                                isSaving={isSavingPassword}
                                currentPassword={currentPassword}
                                newPassword={newPassword}
                                confirmPassword={confirmPassword}
                                passwordChecks={passwordChecks}
                                passwordError={passwordError}
                                passwordSuccess={passwordSuccess}
                                showCurrentPassword={showCurrentPassword}
                                showNewPassword={showNewPassword}
                                showConfirmPassword={showConfirmPassword}
                                onStartEdit={handleStartEditingPassword}
                                onCancel={handleCancelEditingPassword}
                                onSave={handleSavePassword}
                                onCurrentPasswordChange={setCurrentPassword}
                                onNewPasswordChange={setNewPassword}
                                onConfirmPasswordChange={setConfirmPassword}
                                onToggleCurrentPassword={toggleCurrentPassword}
                                onToggleNewPassword={toggleNewPassword}
                                onToggleConfirmPassword={toggleConfirmPassword}
                            />
                        ) : (
                            <ProviderPasswordRow provider={profile.loginProvider} />
                        )}
                        <SecurityLogRow
                            isOpen={isSecurityOpen}
                            isLoading={isSecurityLoading}
                            logs={securityLogs}
                            error={securityError}
                            onToggle={handleToggleSecurity}
                            onRefresh={loadSecurityLogs}
                        />
                        <DeleteAccountRow
                            provider={profile.loginProvider}
                            isOpen={isDeleteOpen}
                            isDeleting={isDeletingAccount}
                            confirmText={deleteConfirmText}
                            password={deletePassword}
                            error={deleteError}
                            success={deleteSuccess}
                            showPassword={showDeletePassword}
                            onToggle={handleToggleDelete}
                            onConfirmTextChange={setDeleteConfirmText}
                            onPasswordChange={setDeletePassword}
                            onTogglePassword={() => setShowDeletePassword((prev) => !prev)}
                            onDelete={handleDeleteAccount}
                        />
                    </SettingsCard>

                    <div className="flex justify-end">
                        <button
                            type="button"
                            onClick={handleLogout}
                            className="inline-flex items-center gap-2 rounded-xl border border-slate-200 bg-white px-4 py-2 text-sm font-semibold text-slate-600 hover:border-red-200 hover:bg-red-50 hover:text-red-600 transition-colors"
                        >
                            <LogOut size={16} />
                            {t('nav_logout')}
                        </button>
                    </div>
                </div>
            </div>
        </main>
    );
}
