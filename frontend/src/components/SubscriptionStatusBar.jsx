import React, { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Clock3, CreditCard, Loader2, ShieldCheck } from 'lucide-react';
import { startBillingCheckout } from '../api/apiClient';
import { billingStatusQuery, queryKeys } from '../api/queries';
import { getAuthState } from '../utils/authStorage';

export function useRemainingCountdown(targetIso, onExpire = null) {
    const [nowMs, setNowMs] = useState(() => Date.now());
    const targetMs = targetIso ? new Date(targetIso).getTime() : NaN;
    const hasTarget = Number.isFinite(targetMs);

    useEffect(() => {
        if (!hasTarget) return undefined;
        setNowMs(Date.now());
        const timer = setInterval(() => {
            const current = Date.now();
            setNowMs(current);
            if (current >= targetMs) {
                clearInterval(timer);
                if (onExpire) onExpire();
            }
        }, 60000);
        return () => clearInterval(timer);
    }, [hasTarget, targetMs, onExpire]);

    if (!hasTarget) return null;
    const diffSec = Math.max(0, Math.floor((targetMs - nowMs) / 1000));
    const days = Math.floor(diffSec / 86400);
    const hours = Math.floor((diffSec % 86400) / 3600);
    const minutes = Math.floor((diffSec % 3600) / 60);
    const seconds = diffSec % 60;

    return {
        totalSeconds: diffSec,
        days,
        hours,
        minutes,
        seconds,
        isZero: diffSec <= 0,
    };
}

export function formatCountdownText(countdown, dayUnit = 'd') {
    if (!countdown || countdown.isZero) return '';
    const roundedDays = Math.max(1, Math.ceil(countdown.totalSeconds / 86400));
    return `${roundedDays}${dayUnit}`;
}

export default function SubscriptionStatusBar({ variant = 'banner', className = '' }) {
    const { t } = useTranslation();
    const navigate = useNavigate();
    const queryClient = useQueryClient();
    const { isLoggedIn, userId } = getAuthState();
    const [isCheckingOut, setIsCheckingOut] = useState(false);

    const { data: status } = useQuery(billingStatusQuery(Boolean(isLoggedIn && userId), userId));

    const isSubscribed = Boolean(status?.is_subscribed);
    const isTrialing = Boolean(status?.is_trial_active);
    const isExpired = status?.access_state === 'expired';
    const targetIso = status?.access_expires_at
        || (isSubscribed ? status?.current_period_end : status?.trial_ends_at)
        || null;

    const countdown = useRemainingCountdown(targetIso, () => {
        if (userId) {
            queryClient.invalidateQueries({ queryKey: queryKeys.billingStatus(userId) });
        }
    });

    if (!isLoggedIn || !userId || !status) return null;

    const amountLabel = status?.amount_label || '€12';
    const priceDisplay = `${amountLabel} / ${t('billing_year')}`;
    const countdownText = formatCountdownText(countdown, t('billing_day_short'));

    const handleSubscribe = async () => {
        if (isCheckingOut) return;
        setIsCheckingOut(true);
        try {
            const res = await startBillingCheckout(status?.default_currency || null);
            if (res?.url) {
                window.location.href = res.url;
                return;
            }
            navigate('/pricing');
        } catch {
            navigate('/pricing');
        } finally {
            setIsCheckingOut(false);
        }
    };

    const tone = isSubscribed
        ? {
            wrap: 'border-emerald-200 bg-emerald-50/90 text-emerald-900',
            icon: 'text-emerald-600',
            time: 'bg-white/80 text-emerald-700 ring-emerald-200',
            btn: 'bg-white text-emerald-700 ring-1 ring-emerald-200 hover:bg-emerald-100/70',
        }
        : isExpired
            ? {
                wrap: 'border-rose-200 bg-rose-50/90 text-rose-900',
                icon: 'text-rose-600',
                time: 'bg-white/80 text-rose-700 ring-rose-200',
                btn: 'bg-rose-600 text-white hover:bg-rose-700 shadow-sm',
            }
            : (status.trial_days_remaining <= 3)
                ? {
                    wrap: 'border-amber-200 bg-amber-50/90 text-amber-900',
                    icon: 'text-amber-600',
                    time: 'bg-white/80 text-amber-800 ring-amber-200',
                    btn: 'bg-slate-900 text-white hover:bg-blue-600 shadow-sm',
                }
                : {
                    wrap: 'border-blue-200 bg-blue-50/90 text-blue-900',
                    icon: 'text-blue-600',
                    time: 'bg-white/85 text-blue-700 ring-blue-200',
                    btn: 'bg-slate-900 text-white hover:bg-blue-600 shadow-sm',
                };

    const labelText = isSubscribed
        ? t('billing_balance_label')
        : isTrialing
            ? t('billing_trial_countdown_label')
            : t('billing_status_expired');

    const isHero = variant === 'hero';

    return (
        <div
            className={`inline-flex flex-wrap items-center justify-center gap-3 rounded-2xl border shadow-sm transition ${
                isHero ? 'px-4 py-2.5' : 'flex w-full justify-between rounded-2xl px-5 py-3.5'
            } ${tone.wrap} ${className}`}
        >
            <div className="flex flex-wrap items-center justify-center gap-2.5">
                {isSubscribed ? (
                    <ShieldCheck size={18} className={`shrink-0 ${tone.icon}`} />
                ) : (
                    <Clock3 size={18} className={`shrink-0 ${tone.icon}`} />
                )}
                <span className="text-sm font-black tracking-tight">{labelText}</span>
                {countdownText && (isSubscribed || isTrialing) && (
                    <span
                        className={`rounded-xl px-3 py-1 font-mono text-sm font-black tabular-nums ring-1 ${tone.time}`}
                    >
                        {countdownText}
                    </span>
                )}
                {isSubscribed && !countdownText && (
                    <span className={`rounded-xl px-3 py-1 text-xs font-bold ring-1 ${tone.time}`}>
                        {t('billing_status_subscribed')}
                    </span>
                )}
            </div>

            {isSubscribed ? (
                <Link
                    to="/pricing"
                    className={`inline-flex shrink-0 items-center gap-1.5 rounded-xl px-4 py-2 text-xs font-black transition ${tone.btn}`}
                >
                    <CreditCard size={14} />
                    {t('billing_manage_cta')}
                </Link>
            ) : (
                <button
                    type="button"
                    onClick={handleSubscribe}
                    disabled={isCheckingOut}
                    className={`inline-flex shrink-0 items-center gap-1.5 rounded-xl px-4 py-2 text-xs font-black transition disabled:opacity-60 ${tone.btn}`}
                >
                    {isCheckingOut ? <Loader2 size={14} className="animate-spin" /> : <CreditCard size={14} />}
                    {t('billing_subscribe_short', { price: priceDisplay })}
                </button>
            )}
        </div>
    );
}
