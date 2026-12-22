import React, { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { AnimatePresence, motion } from 'framer-motion';
import { CreditCard, Loader2, Sparkles, X } from 'lucide-react';
import { startBillingCheckout } from '../api/apiClient';
import { billingPlansQuery } from '../api/queries';

const CURRENCY_STORAGE_KEY = 'chilan_billing_currency';

const readSavedCurrency = () => {
    try {
        return localStorage.getItem(CURRENCY_STORAGE_KEY) || '';
    } catch {
        return '';
    }
};

export default function PaywallModal() {
    const { t } = useTranslation();
    const [open, setOpen] = useState(false);
    const [detail, setDetail] = useState(null);
    const [selectedCurrency, setSelectedCurrency] = useState(readSavedCurrency);
    const [isLoading, setIsLoading] = useState(false);
    const [error, setError] = useState('');

    const { data: plansData } = useQuery({
        ...billingPlansQuery(),
        enabled: open,
    });

    const plans = useMemo(() => plansData?.plans || [], [plansData]);
    const activePlan = useMemo(() => {
        if (!plans.length) return null;
        return (
            plans.find((p) => p.currency === selectedCurrency)
            || plans.find((p) => p.currency === plansData?.default_currency)
            || plans[0]
        );
    }, [plans, plansData?.default_currency, selectedCurrency]);

    useEffect(() => {
        const handlePaywall = (event) => {
            setDetail(event?.detail || null);
            setSelectedCurrency(readSavedCurrency());
            setError('');
            setOpen(true);
        };
        window.addEventListener('chilan:paywall', handlePaywall);
        return () => window.removeEventListener('chilan:paywall', handlePaywall);
    }, []);

    const handleCurrencyChange = (currency) => {
        setSelectedCurrency(currency);
        try {
            localStorage.setItem(CURRENCY_STORAGE_KEY, currency);
        } catch {
            // ignore storage errors
        }
    };

    const handleSubscribe = async () => {
        setIsLoading(true);
        setError('');
        try {
            const res = await startBillingCheckout(activePlan?.currency || null);
            if (res?.url) {
                window.location.href = res.url;
                return;
            }
            setError(t('billing_checkout_unavailable'));
        } catch (err) {
            const message = err?.response?.data?.detail;
            setError(typeof message === 'string' ? message : t('billing_checkout_unavailable'));
        } finally {
            setIsLoading(false);
        }
    };

    const amountLabel = activePlan?.amount_label || '€12';
    const monthlyAmount = (activePlan?.monthly_equiv || '€1 / month').split('/')[0].trim();
    const priceDisplay = `${amountLabel} / ${t('billing_year')}`;
    const monthlyEquiv = monthlyAmount;

    return (
        <AnimatePresence>
            {open && (
                <div className="fixed inset-0 z-[100] flex items-center justify-center p-4">
                    <motion.div
                        initial={{ opacity: 0 }}
                        animate={{ opacity: 1 }}
                        exit={{ opacity: 0 }}
                        onClick={() => setOpen(false)}
                        className="absolute inset-0 bg-slate-900/50 backdrop-blur-sm"
                    />
                    <motion.div
                        role="dialog"
                        aria-modal="true"
                        aria-labelledby="paywall-modal-title"
                        initial={{ opacity: 0, scale: 0.95, y: 12 }}
                        animate={{ opacity: 1, scale: 1, y: 0 }}
                        exit={{ opacity: 0, scale: 0.95, y: 12 }}
                        className="relative z-10 w-full max-w-md rounded-3xl border border-slate-200 bg-white p-8 shadow-2xl"
                    >
                        <button
                            type="button"
                            onClick={() => setOpen(false)}
                            aria-label={t('billing_close')}
                            className="absolute right-5 top-5 rounded-xl p-2 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700"
                        >
                            <X size={18} />
                        </button>

                        <div className="mb-5 inline-flex h-12 w-12 items-center justify-center rounded-2xl bg-blue-50 text-blue-600">
                            <Sparkles size={24} />
                        </div>

                        <h2 id="paywall-modal-title" className="text-2xl font-black text-slate-900">
                            {t('billing_paywall_title')}
                        </h2>
                        <p className="mt-2 text-sm font-medium leading-relaxed text-slate-500">
                            {detail?.message || t('billing_paywall_desc', { price: priceDisplay })}
                        </p>

                        {plans.length > 1 && (
                            <div className="mt-4 flex flex-wrap gap-2">
                                {plans.map((plan) => {
                                    const active = plan.currency === activePlan?.currency;
                                    return (
                                        <button
                                            key={plan.currency}
                                            type="button"
                                            onClick={() => handleCurrencyChange(plan.currency)}
                                            className={`rounded-xl px-3 py-1.5 text-xs font-black transition ${
                                                active
                                                    ? 'bg-slate-900 text-white'
                                                    : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
                                            }`}
                                        >
                                            {plan.currency} · {plan.amount_label}
                                        </button>
                                    );
                                })}
                            </div>
                        )}

                        <div className="mt-5 rounded-2xl border border-blue-100 bg-blue-50/70 p-4">
                            <div className="flex items-baseline justify-between">
                                <span className="text-sm font-black text-slate-700">{t('billing_plan_name')}</span>
                                <span className="text-2xl font-black text-blue-600">
                                    {amountLabel}<span className="text-sm font-bold text-slate-500"> / {t('billing_year')}</span>
                                </span>
                            </div>
                            <p className="mt-1 text-xs font-semibold text-slate-500">
                                {t('billing_plan_equiv_dynamic', { monthly: monthlyEquiv, price: priceDisplay })}
                            </p>
                        </div>

                        {error && (
                            <p className="mt-4 rounded-xl bg-rose-50 px-4 py-2.5 text-xs font-bold text-rose-600">
                                {error}
                            </p>
                        )}

                        <div className="mt-6 flex flex-col gap-3">
                            <button
                                type="button"
                                onClick={handleSubscribe}
                                disabled={isLoading}
                                className="flex w-full items-center justify-center gap-2 rounded-2xl bg-slate-900 px-5 py-3.5 text-sm font-black text-white transition hover:bg-blue-600 disabled:opacity-60"
                            >
                                {isLoading ? <Loader2 size={18} className="animate-spin" /> : <CreditCard size={18} />}
                                {t('billing_subscribe_cta_dynamic', { price: priceDisplay })}
                            </button>
                            <Link
                                to="/pricing"
                                onClick={() => setOpen(false)}
                                className="w-full rounded-2xl border border-slate-200 px-5 py-3 text-center text-sm font-bold text-slate-600 transition hover:bg-slate-50"
                            >
                                {t('billing_view_details')}
                            </Link>
                        </div>
                    </motion.div>
                </div>
            )}
        </AnimatePresence>
    );
}
