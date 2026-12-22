import { useEffect, useState } from 'react';
import apiClient from '../../../api/apiClient';
import { AUTH_USER_EMAIL_KEY } from '../../../utils/authStorage';

export default function useProfileSection(userId, userEmail) {
    const [profile, setProfile] = useState({
        email: userEmail || '',
        loginProvider: 'password',
    });
    const [isProfileLoading, setIsProfileLoading] = useState(Boolean(userId));

    useEffect(() => {
        let active = true;
        const loadProfile = async () => {
            if (!userId) {
                setIsProfileLoading(false);
                return;
            }
            setIsProfileLoading(true);
            try {
                const res = await apiClient.get(`/auth/profile/${userId}`);
                if (!active) return;
                const next = {
                    email: res.data.email || userEmail || '',
                    loginProvider: res.data.login_provider || 'password',
                };
                setProfile(next);
                if (next.email) localStorage.setItem(AUTH_USER_EMAIL_KEY, next.email);
            } catch {
                // 保留已有邮箱信息，不阻断页面
            } finally {
                if (active) setIsProfileLoading(false);
            }
        };
        loadProfile();
        return () => { active = false; };
    }, [userId, userEmail]);

    return {
        profile,
        isProfileLoading,
    };
}
