import React, { useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { motion } from 'framer-motion';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { CreditCard, Loader2, Sparkles } from 'lucide-react';
import { openBillingPortal, startBillingCheckout } from '../api/apiClient';
import { billingPlansQuery, billingStatusQuery, queryKeys } from '../api/queries';
import { getAuthState } from '../utils/authStorage';
import { formatCountdownText, useRemainingCountdown } from '../components/SubscriptionStatusBar';

const CURRENCY_STORAGE_KEY = 'chilan_billing_currency';

const readSavedCurrency = () => {
    try {
        return localStorage.getItem(CURRENCY_STORAGE_KEY) || '';
    } catch {
        return '';
    }
};

export default function Pricing() {
    const { t, i18n } = useTranslation();
    const queryClient = useQueryClient();
    const [searchParams] = useSearchParams();
    const checkoutResult = searchParams.get('checkout');
    const { isLoggedIn, userId } = getAuthState();

    const [selectedCurrency, setSelectedCurrency] = useState(readSavedCurrency);
    const [isSubmitting, setIsSubmitting] = useState(false);
    const [actionError, setActionError] = useState('');

    const { data: plansData } = useQuery(billingPlansQuery());
    const { data: status, isLoading } = useQuery(billingStatusQuery(Boolean(isLoggedIn && userId), userId));

    const plans = useMemo(() => plansData?.plans || [], [plansData]);
    const activePlan = useMemo(() => {
        if (!plans.length) return null;
        return (
            plans.find((p) => p.currency === selectedCurrency)
            || plans.find((p) => p.currency === status?.currency && status?.is_subscribed)
            || plans.find((p) => p.currency === plansData?.default_currency)
            || plans[0]
        );
    }, [plans, plansData?.default_currency, selectedCurrency, status?.currency, status?.is_subscribed]);

    useEffect(() => {
        if (checkoutResult === 'success' && isLoggedIn && userId) {
            queryClient.invalidateQueries({ queryKey: queryKeys.billingStatus(userId) });
        }
    }, [checkoutResult, isLoggedIn, queryClient, userId]);

    const handleCurrencyChange = (currency) => {
        setSelectedCurrency(currency);
        try {
            localStorage.setItem(CURRENCY_STORAGE_KEY, currency);
        } catch {
            // ignore storage errors
        }
    };

    const handleSubscribe = async () => {
        setIsSubmitting(true);
        setActionError('');
        try {
            const res = await startBillingCheckout(activePlan?.currency || null);
            if (res?.url) {
                window.location.href = res.url;
                return;
            }
            setActionError(t('billing_checkout_unavailable'));
        } catch (err) {
            const message = err?.response?.data?.detail;
            setActionError(typeof message === 'string' ? message : t('billing_checkout_unavailable'));
        } finally {
            setIsSubmitting(false);
        }
    };

    const handleManage = async () => {
        setIsSubmitting(true);
        setActionError('');
        try {
            const res = await openBillingPortal();
            if (res?.url) {
                window.location.href = res.url;
                return;
            }
            setActionError(t('billing_portal_unavailable'));
        } catch (err) {
            const message = err?.response?.data?.detail;
            setActionError(typeof message === 'string' ? message : t('billing_portal_unavailable'));
        } finally {
            setIsSubmitting(false);
        }
    };

    const isSubscribed = Boolean(status?.is_subscribed);
    const isTrialing = Boolean(status?.is_trial_active);
    const billingConfigured = Boolean(plansData?.billing_configured ?? status?.billing_configured);

    const statusTargetIso = status?.access_expires_at
        || (isSubscribed ? status?.current_period_end : status?.trial_ends_at)
        || null;
    const statusCountdown = useRemainingCountdown(statusTargetIso);
    const statusCountdownText = formatCountdownText(statusCountdown, t('billing_day_short'));

    const amountLabel = activePlan?.amount_label || status?.amount_label || '€12';
    const priceDisplay = `${amountLabel} / ${t('billing_year')}`;

    return (
        <main className="min-h-screen bg-slate-50 px-6 pb-24 pt-28 text-slate-900">
            <motion.div
                initial={{ opacity: 0, y: 14 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ type: 'spring', stiffness: 140, damping: 22 }}
                className="mx-auto max-w-3xl"
            >
                <div className="text-center">
                    <div className="mb-4 inline-flex items-center gap-2 rounded-full bg-blue-50 px-4 py-1.5 text-xs font-black uppercase tracking-widest text-blue-700 ring-1 ring-inset ring-blue-700/10">
                        <Sparkles size={14} /> {t('billing_badge')}
                    </div>
                    <h1 className="text-balance text-4xl font-black tracking-tight md:text-5xl">
                        {t('billing_page_title_prefix')}{' '}
                        <span className="whitespace-nowrap">{priceDisplay}</span>
                    </h1>
                </div>

                {checkoutResult === 'success' && (
                    <div className="mt-8 rounded-2xl border border-emerald-200 bg-emerald-50 px-5 py-4 text-center text-sm font-bold text-emerald-700">
                        {t('billing_checkout_success')}
                    </div>
                )}
                {checkoutResult === 'cancel' && (
                    <div className="mt-8 rounded-2xl border border-amber-200 bg-amber-50 px-5 py-4 text-center text-sm font-bold text-amber-700">
                        {t('billing_checkout_cancel')}
                    </div>
                )}

                {isLoggedIn && !isLoading && status && (
                    <p className="mt-6 text-center text-sm font-medium text-slate-500 tabular-nums">
                        {isSubscribed
                            ? (statusCountdownText
                                ? `${t('billing_balance_label')} ${statusCountdownText}`
                                : t('billing_status_subscribed'))
                            : isTrialing
                                ? (statusCountdownText
                                    ? `${t('billing_trial_countdown_label')} ${statusCountdownText}`
                                    : t('billing_status_trialing', { days: status.trial_days_remaining }))
                                : t('billing_status_expired')}
                        {status.current_period_end && isSubscribed && (
                            <> · {status.cancel_at_period_end
                                ? t('billing_ends_on', { date: new Date(status.current_period_end).toLocaleDateString(i18n.resolvedLanguage || undefined) })
                                : t('billing_renews_on', { date: new Date(status.current_period_end).toLocaleDateString(i18n.resolvedLanguage || undefined) })}</>
                        )}
                    </p>
                )}

                <section className="mt-8 rounded-[2.5rem] border border-slate-200 bg-white p-8 shadow-xl shadow-slate-200/50 md:p-10">
                    {plans.length > 1 && !isSubscribed && (
                        <div className="mb-6 flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-5">
                            <span className="text-xs font-black uppercase tracking-widest text-slate-400">
                                {t('billing_currency_label')}
                            </span>
                            <div className="flex flex-wrap gap-2">
                                {plans.map((plan) => {
                                    const active = plan.currency === activePlan?.currency;
                                    return (
                                        <button
                                            key={plan.currency}
                                            type="button"
                                            onClick={() => handleCurrencyChange(plan.currency)}
                                            className={`rounded-xl px-4 py-2 text-xs font-black transition ${
                                                active
                                                    ? 'bg-slate-900 text-white shadow-sm'
                                                    : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
                                            }`}
                                        >
                                            {plan.currency} · {plan.amount_label}
                                        </button>
                                    );
                                })}
                            </div>
                        </div>
                    )}

                    <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
                        <p className="text-sm font-black uppercase tracking-widest text-blue-600">
                            {t('billing_plan_name')}
                        </p>
                        <div>
                            <span className="text-5xl font-black tracking-tight text-slate-900">{amountLabel}</span>
                            <span className="ml-1 text-base font-bold text-slate-400">/ {t('billing_year')}</span>
                        </div>
                    </div>

                    {actionError && (
                        <p className="mt-6 rounded-2xl bg-rose-50 px-4 py-3 text-sm font-bold text-rose-600">
                            {actionError}
                        </p>
                    )}

                    <div className="mt-8">
                        {!isLoggedIn ? (
                            <Link
                                to="/auth"
                                className="flex w-full items-center justify-center gap-2 rounded-2xl bg-slate-900 px-6 py-4 text-base font-black text-white shadow-lg transition hover:bg-blue-600"
                            >
                                {t('billing_start_trial_cta')}
                            </Link>
                        ) : isSubscribed ? (
                            <button
                                type="button"
                                onClick={handleManage}
                                disabled={isSubmitting}
                                className="flex w-full items-center justify-center gap-2 rounded-2xl border border-slate-300 bg-white px-6 py-4 text-base font-black text-slate-900 transition hover:bg-slate-50 disabled:opacity-60"
                            >
                                {isSubmitting ? <Loader2 size={18} className="animate-spin" /> : <CreditCard size={18} />}
                                {t('billing_manage_cta')}
                            </button>
                        ) : (
                            <button
                                type="button"
                                onClick={handleSubscribe}
                                disabled={isSubmitting}
                                className="flex w-full items-center justify-center gap-2 rounded-2xl bg-slate-900 px-6 py-4 text-base font-black text-white shadow-lg transition hover:bg-blue-600 disabled:opacity-60"
                            >
                                {isSubmitting ? <Loader2 size={18} className="animate-spin" /> : <CreditCard size={18} />}
                                {t('billing_subscribe_cta_dynamic', { price: priceDisplay })}
                            </button>
                        )}
                    </div>

                    {!billingConfigured && (
                        <p className="mt-4 text-center text-xs font-semibold text-amber-600">
                            {t('billing_not_configured_hint')}
                        </p>
                    )}
                </section>
            </motion.div>
        </main>
    );
}
