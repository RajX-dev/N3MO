const PLAN_META = {
    none: { label: 'No Active Plan', next: 'free', nextLabel: 'Start Free Plan ($0/mo)' },
    free: { label: 'Free', next: 'standard', nextLabel: 'Upgrade to Standard ($15/mo)' },
    standard: { label: 'Standard', next: 'pro', nextLabel: 'Upgrade to Pro ($49/mo)' },
    pro: { label: 'Pro', next: 'team_basic', nextLabel: 'Upgrade to Team ($149/mo)' },
    team_basic: { label: 'Team', next: 'team_pro', nextLabel: 'Upgrade to Scale ($299/mo)' },
    team_pro: { label: 'Scale', next: null, nextLabel: null },
    enterprise: { label: 'Enterprise', next: null, nextLabel: null },
};

let toastTimer = null;

function showToast(message, variant = 'success') {
    const toast = document.getElementById('dash-toast');
    const icon = document.getElementById('dash-toast-icon');
    const text = document.getElementById('dash-toast-text');
    if (!toast || !icon || !text) return;

    toast.classList.remove('is-success', 'is-error', 'is-visible');
    toast.classList.add(variant === 'error' ? 'is-error' : 'is-success');
    icon.className = variant === 'error'
        ? 'fa-solid fa-circle-exclamation'
        : 'fa-solid fa-circle-check';
    text.textContent = message;

    requestAnimationFrame(() => toast.classList.add('is-visible'));
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.classList.remove('is-visible'), 2600);
}

function formatLimit(value, unit = '') {
    if (value === -1) return 'Unlimited';
    if (!value || value <= 0) return '0' + unit;
    return Number(value).toLocaleString() + unit;
}

function formatCompactNum(num) {
    if (num >= 1_000_000) return (num / 1_000_000).toFixed(1).replace(/\.0$/, '') + 'M';
    if (num >= 1_000) return (num / 1_000).toFixed(1).replace(/\.0$/, '') + 'K';
    return String(num);
}

async function copyText(value, successMsg) {
    try {
        if (navigator.clipboard && window.isSecureContext) {
            await navigator.clipboard.writeText(value);
        } else {
            const temp = document.createElement('textarea');
            temp.value = value;
            temp.style.position = 'fixed';
            temp.style.opacity = '0';
            document.body.appendChild(temp);
            temp.select();
            document.execCommand('copy');
            document.body.removeChild(temp);
        }
        showToast(successMsg, 'success');
        return true;
    } catch {
        showToast('Clipboard permission denied. Copy manually.', 'error');
        return false;
    }
}

function initAmbientMouseGlow() {
    const mouseGlow = document.getElementById('apple-mouse-glow');
    if (!mouseGlow) return;

    let targetX = window.innerWidth / 2;
    let targetY = window.innerHeight / 2;
    let currentX = targetX;
    let currentY = targetY;
    let active = false;
    let animId = null;

    function tick() {
        currentX += (targetX - currentX) * 0.08;
        currentY += (targetY - currentY) * 0.08;
        mouseGlow.style.left = `${currentX}px`;
        mouseGlow.style.top = `${currentY}px`;

        if (Math.abs(targetX - currentX) > 0.2 || Math.abs(targetY - currentY) > 0.2) {
            animId = requestAnimationFrame(tick);
        } else {
            animId = null;
        }
    }

    window.addEventListener('mousemove', (e) => {
        targetX = e.clientX;
        targetY = e.clientY;
        if (!active) {
            mouseGlow.style.opacity = '1';
            active = true;
        }
        if (!animId) animId = requestAnimationFrame(tick);
    }, { passive: true });

    document.addEventListener('mouseleave', () => {
        mouseGlow.style.opacity = '0';
        active = false;
    });
}

function setProgressBar(barEl, pct, forceDanger = false) {
    if (!barEl) return;
    const clamped = Math.max(0, Math.min(100, pct));
    barEl.style.width = `${clamped}%`;
    barEl.classList.remove('is-warn', 'is-danger');
    if (forceDanger || clamped >= 95) {
        barEl.classList.add('is-danger');
    } else if (clamped >= 75) {
        barEl.classList.add('is-warn');
    }
}

function renderTrackedRepos(locStats, perRepoLimit) {
    const listEl = document.getElementById('repos-list');
    const emptyEl = document.getElementById('repos-empty');
    const countBadge = document.getElementById('repos-count-badge');
    const descEl = document.getElementById('repos-card-desc');
    if (!listEl || !emptyEl) return;

    const repos = (locStats && Array.isArray(locStats.per_repo)) ? locStats.per_repo : [];
    listEl.textContent = '';

    if (countBadge) {
        countBadge.textContent = `${repos.length} tracked`;
    }
    if (descEl) {
        descEl.textContent = perRepoLimit === -1
            ? 'Live line-of-code telemetry across your repositories (unlimited per repo).'
            : perRepoLimit > 0
                ? `Live line-of-code telemetry (per-repo limit: ${Number(perRepoLimit).toLocaleString()} LOC).`
                : 'Live line-of-code telemetry across repositories analyzed by your workspace.';
    }

    if (repos.length === 0) {
        emptyEl.style.display = 'flex';
        return;
    }

    emptyEl.style.display = 'none';
    repos.forEach((repo) => {
        const item = document.createElement('div');
        item.className = 'dash-repo-item';

        const top = document.createElement('div');
        top.className = 'dash-repo-top';

        const link = document.createElement('a');
        link.className = 'dash-repo-link';
        link.href = `https://github.com/${repo.repo_full_name}`;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';

        const icon = document.createElement('i');
        icon.className = 'fa-brands fa-github';
        const nameSpan = document.createElement('span');
        nameSpan.textContent = repo.repo_full_name;
        link.appendChild(icon);
        link.appendChild(nameSpan);

        const locVal = Number(repo.loc || 0);
        const locSpan = document.createElement('span');
        locSpan.className = 'dash-repo-loc';
        locSpan.textContent = perRepoLimit > 0
            ? `${locVal.toLocaleString()} / ${formatCompactNum(perRepoLimit)} LOC`
            : `${locVal.toLocaleString()} LOC`;

        top.appendChild(link);
        top.appendChild(locSpan);
        item.appendChild(top);

        if (perRepoLimit > 0) {
            const track = document.createElement('div');
            track.className = 'dash-progress-track';
            const fill = document.createElement('div');
            fill.className = 'dash-progress-fill';
            const pct = (locVal / perRepoLimit) * 100;
            setProgressBar(fill, pct, locVal > perRepoLimit);
            track.appendChild(fill);
            item.appendChild(track);
        }

        listEl.appendChild(item);
    });
}

function updatePlanCardsState(planType, hasAccess, isTrial) {
    const sectionTitle = document.getElementById('plans-section-title');
    const sectionSub = document.getElementById('plans-section-sub');

    if (sectionTitle && sectionSub) {
        if (!hasAccess) {
            sectionTitle.textContent = 'Activate a plan to unlock PR checks';
            sectionSub.textContent = 'Your indexed repositories stay safe for 30 days. Pick any plan to resume automated analysis.';
        } else if (isTrial) {
            sectionTitle.textContent = 'Lock in a plan before your trial ends';
            sectionSub.textContent = 'Subscribe anytime to keep uninterrupted GitHub PR impact checks.';
        } else {
            sectionTitle.textContent = 'Manage or upgrade your plan';
            sectionSub.textContent = 'Any remaining days on your active subscription automatically roll over when upgrading.';
        }
    }

    document.querySelectorAll('.dash-pricing-grid .price-card').forEach((card) => {
        const tier = card.getAttribute('data-tier');
        const btn = card.querySelector('.upgrade-btn');
        const existingTag = card.querySelector('.dash-current-tag');
        if (existingTag) existingTag.remove();
        card.classList.remove('is-current');

        if (!btn && tier !== 'enterprise') return;
        const label = PLAN_META[tier]?.label || tier;

        if (hasAccess && !isTrial && tier === planType) {
            card.classList.add('is-current');
            const tag = document.createElement('div');
            tag.className = 'dash-current-tag';
            tag.textContent = 'Current Plan';
            card.appendChild(tag);
            if (btn) {
                btn.disabled = true;
                btn.textContent = 'Active Plan';
            }
        } else if (hasAccess && isTrial && tier === planType) {
            card.classList.add('is-current');
            const tag = document.createElement('div');
            tag.className = 'dash-current-tag';
            tag.textContent = 'Active Trial';
            card.appendChild(tag);
            if (btn) {
                btn.disabled = false;
                btn.textContent = `Subscribe to ${label}`;
            }
        } else if (btn) {
            btn.disabled = false;
            btn.textContent = hasAccess ? `Switch to ${label}` : `Select ${label}`;
        }
    });
}

document.addEventListener('DOMContentLoaded', () => {
    initAmbientMouseGlow();

    const loadingEl = document.getElementById('loading');
    const errorEl = document.getElementById('load-error');
    const errorMsgEl = document.getElementById('load-error-msg');
    const retryBtn = document.getElementById('retry-load-btn');
    const contentEl = document.getElementById('dashboard-content');

    const avatarEl = document.getElementById('user-avatar');
    const navAvatarEl = document.getElementById('nav-avatar');
    const navUserChip = document.getElementById('nav-user-chip');
    const navUsernameEl = document.getElementById('nav-username');
    const nameEl = document.getElementById('user-name');
    const githubIdEl = document.getElementById('user-github-id');
    const planBadge = document.getElementById('plan-badge');

    const secretInput = document.getElementById('webhook-secret-input');
    const payloadInput = document.getElementById('webhook-payload-input');
    const copyUrlBtn = document.getElementById('copy-url-btn');
    const copySecretBtn = document.getElementById('copy-secret-btn');
    const toggleSecretBtn = document.getElementById('toggle-secret-btn');
    const logoutBtn = document.getElementById('logout-btn');

    let userData = null;

    async function loadDashboard() {
        loadingEl.style.display = 'flex';
        errorEl.style.display = 'none';
        contentEl.style.display = 'none';

        try {
            const response = await fetch('/api/user/dashboard-data', { credentials: 'include' });
            if (!response.ok) {
                if (response.status === 401) {
                    window.location.href = '/api/auth/login';
                    return;
                }
                throw new Error(`Server returned ${response.status} ${response.statusText}`);
            }

            const data = await response.json();
            userData = data;

            let saasMode = true;
            try {
                const configRes = await fetch('/api/config');
                if (configRes.ok) {
                    const configData = await configRes.json();
                    saasMode = Boolean(configData.saas_mode);
                }
            } catch {
                // Default to SaaS UI if /api/config cannot be reached
            }

            const username = data.user?.username || 'developer';
            const avatarSrc = data.user?.avatar_url || `https://github.com/${encodeURIComponent(username)}.png`;

            avatarEl.src = avatarSrc;
            avatarEl.alt = `${username} avatar`;
            nameEl.textContent = `@${username}`;
            githubIdEl.textContent = `ID ${data.user?.github_id ?? '—'}`;

            if (navAvatarEl && navUsernameEl && navUserChip) {
                navAvatarEl.src = avatarSrc;
                navUsernameEl.textContent = username;
                navUserChip.style.display = 'inline-flex';
            }

            const sub = data.subscription || {};
            const planType = sub.plan_type || 'none';
            const dbStatus = sub.status || 'none';
            const isTrial = dbStatus === 'trialing';
            const expD = sub.expires_at ? new Date(sub.expires_at) : null;
            const nowMs = Date.now();
            const diffMs = expD ? (expD.getTime() - nowMs) : null;
            const diffDays = diffMs !== null ? Math.max(0, Math.ceil(diffMs / (1000 * 60 * 60 * 24))) : null;

            const isExpired =
                dbStatus === 'expired' ||
                dbStatus === 'none' ||
                dbStatus === 'cancelled' ||
                dbStatus === 'past_due' ||
                planType === 'none' ||
                (diffMs !== null && diffMs <= 0);

            const hasAccess = !isExpired && (dbStatus === 'active' || isTrial);
            const planLabel = PLAN_META[planType]?.label || planType.toUpperCase();

            // Started date
            const startedMeta = document.getElementById('sub-started-meta');
            const subStartEl = document.getElementById('sub-start-date');
            if (sub.created_at && startedMeta && subStartEl) {
                subStartEl.textContent = new Date(sub.created_at).toLocaleDateString(undefined, {
                    year: 'numeric', month: 'short', day: 'numeric'
                });
                startedMeta.style.display = 'inline-flex';
            }

            // Status Badge & Hero Controls
            const heroWebhookBtn = document.getElementById('hero-webhook-btn');
            const heroUpgradeCta = document.getElementById('hero-upgrade-cta');
            const plansSection = document.getElementById('plans-section');
            const kpiGrid = document.getElementById('kpi-grid');

            planBadge.className = 'dash-status-pill';
            contentEl.classList.toggle('is-unlicensed', saasMode && !hasAccess);

            if (!saasMode) {
                planBadge.textContent = 'CLI ONLY';
                planBadge.classList.add('is-cli');
                if (plansSection) plansSection.style.display = 'none';
                if (kpiGrid) kpiGrid.style.display = 'none';
                if (heroUpgradeCta) heroUpgradeCta.style.display = 'none';
                if (heroWebhookBtn) heroWebhookBtn.style.display = 'none';
                document.getElementById('community-card').style.display = 'block';
                document.getElementById('plan-overview-card').style.display = 'none';
                document.getElementById('webhook-section').style.display = 'none';
            } else {
                document.getElementById('community-card').style.display = 'none';
                if (plansSection) plansSection.style.display = 'flex';
                if (kpiGrid) kpiGrid.style.display = 'grid';

                if (hasAccess) {
                    if (isTrial) {
                        planBadge.textContent = `${planLabel.toUpperCase()} TRIAL`;
                        planBadge.classList.add('is-trial');
                    } else if (planType.startsWith('team')) {
                        planBadge.textContent = `${planLabel.toUpperCase()} ACTIVE`;
                        planBadge.classList.add('is-team');
                    } else {
                        planBadge.textContent = `${planLabel.toUpperCase()} ACTIVE`;
                        planBadge.classList.add('is-active');
                    }
                    if (heroWebhookBtn) heroWebhookBtn.style.display = 'inline-flex';
                    if (heroUpgradeCta) {
                        heroUpgradeCta.style.display = planType === 'enterprise' ? 'none' : 'inline-flex';
                        heroUpgradeCta.innerHTML = isTrial
                            ? '<i class="fa-solid fa-bolt"></i> Subscribe Now'
                            : '<i class="fa-solid fa-arrow-up-right-dots"></i> Upgrade Plan';
                    }
                } else {
                    const hadPriorPlan = planType !== 'none' && planType !== 'free';
                    planBadge.textContent = isTrial ? 'TRIAL ENDED' : (hadPriorPlan ? 'EXPIRED' : 'NO ACTIVE PLAN');
                    planBadge.classList.add('is-expired');
                    if (heroWebhookBtn) heroWebhookBtn.style.display = 'none';
                    if (heroUpgradeCta) {
                        heroUpgradeCta.style.display = 'inline-flex';
                        heroUpgradeCta.innerHTML = '<i class="fa-solid fa-bolt"></i> Activate Plan';
                    }
                }

                // Alert Banner
                const alertEl = document.getElementById('dash-alert');
                const alertTitle = document.getElementById('dash-alert-title');
                const alertDesc = document.getElementById('dash-alert-desc');
                const alertCta = document.getElementById('dash-alert-cta');
                const alertIcon = document.getElementById('dash-alert-icon-el');

                alertEl.classList.remove('dash-alert--warning', 'dash-alert--danger');
                if (!hasAccess) {
                    alertEl.style.display = 'flex';
                    alertEl.classList.add('dash-alert--danger');
                    alertIcon.className = 'fa-solid fa-lock';
                    alertTitle.textContent = isTrial
                        ? 'Your 15-day Pro trial has ended'
                        : (planType !== 'none' && planType !== 'free'
                            ? 'Your subscription has expired'
                            : 'No active subscription');
                    alertDesc.textContent = 'GitHub PR impact checks and your webhook secret are paused until you activate a plan. Your indexed repos stay safe for 30 days.';
                    alertCta.textContent = 'Choose a Plan';
                } else if ((isTrial && diffDays !== null && diffDays <= 5) || data.expiry_warning) {
                    alertEl.style.display = 'flex';
                    alertEl.classList.add('dash-alert--warning');
                    alertIcon.className = 'fa-solid fa-hourglass-half';
                    alertTitle.textContent = isTrial
                        ? `Your free trial ends in ${diffDays} ${diffDays === 1 ? 'day' : 'days'}`
                        : `Your ${planLabel} plan renews in ${diffDays} ${diffDays === 1 ? 'day' : 'days'}`;
                    alertDesc.textContent = 'Upgrade or renew ahead of expiry to avoid any interruption to PR impact reviews.';
                    alertCta.textContent = isTrial ? 'Subscribe Now' : 'Renew Plan';
                } else {
                    alertEl.style.display = 'none';
                }

                // KPI Cards
                const kpiPlanName = document.getElementById('kpi-plan-name');
                const kpiPlanSub = document.getElementById('kpi-plan-sub');
                const subExpiresEl = document.getElementById('sub-expires-in');
                const kpiExpiryDate = document.getElementById('kpi-expiry-date');
                const kpiTimeBar = document.getElementById('kpi-time-bar');

                kpiPlanName.textContent = hasAccess ? (isTrial ? `${planLabel} Trial` : planLabel) : (planType !== 'none' ? `${planLabel} (Expired)` : 'Unlicensed');
                kpiPlanSub.textContent = hasAccess
                    ? (isTrial ? '15-day complimentary trial' : (planType === 'free' ? 'Free OSS & Starter plan' : 'Active SaaS subscription'))
                    : 'Upgrade required for PR checks';

                if (!hasAccess && (dbStatus !== 'none' && planType !== 'none')) {
                    subExpiresEl.textContent = 'Expired';
                    subExpiresEl.style.color = '#fb7185';
                    kpiExpiryDate.textContent = expD ? `Ended ${expD.toLocaleDateString()}` : 'Subscription inactive';
                    setProgressBar(kpiTimeBar, 100, true);
                } else if (hasAccess && expD) {
                    subExpiresEl.textContent = `${diffDays} ${diffDays === 1 ? 'day' : 'days'}`;
                    subExpiresEl.style.color = diffDays <= 5 ? '#fbbf24' : 'var(--text-primary)';
                    kpiExpiryDate.textContent = `Until ${expD.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })}`;
                    const cycleDays = isTrial ? 15 : 30;
                    const pctLeft = Math.min(100, Math.max(5, (diffDays / cycleDays) * 100));
                    kpiTimeBar.style.width = `${pctLeft}%`;
                    kpiTimeBar.classList.remove('is-warn', 'is-danger');
                    if (diffDays <= 5) kpiTimeBar.classList.add('is-warn');
                } else if (hasAccess) {
                    subExpiresEl.textContent = planType === 'free' ? 'Free Forever' : 'Lifetime';
                    subExpiresEl.style.color = 'var(--accent-green)';
                    kpiExpiryDate.textContent = 'No expiration date';
                    kpiTimeBar.style.width = '100%';
                } else {
                    subExpiresEl.textContent = 'Inactive';
                    subExpiresEl.style.color = 'var(--text-secondary)';
                    kpiExpiryDate.textContent = 'Select a plan below';
                    kpiTimeBar.style.width = '0%';
                }

                // Repos & LOC KPIs
                const totalRepos = Number(data.loc_stats?.total_repos || 0);
                const reposLimit = Number(data.repos_limit || 0);
                const totalLoc = Number(data.loc_stats?.total_loc || 0);
                const locLimit = Number(data.loc_limit || 0);
                const perRepoLimit = Number(data.loc_per_repo_limit || 0);

                const kpiReposVal = document.getElementById('kpi-repos-val');
                const kpiReposSub = document.getElementById('kpi-repos-sub');
                const kpiReposBar = document.getElementById('kpi-repos-bar');

                if (reposLimit === -1) {
                    kpiReposVal.textContent = `${totalRepos} / ∞`;
                    kpiReposSub.textContent = 'Unlimited repositories';
                    setProgressBar(kpiReposBar, totalRepos > 0 ? 35 : 0);
                } else if (reposLimit > 0) {
                    kpiReposVal.textContent = `${totalRepos} / ${reposLimit}`;
                    const repoPct = Math.round((totalRepos / reposLimit) * 100);
                    kpiReposSub.textContent = `${Math.min(repoPct, 100)}% of repository quota`;
                    setProgressBar(kpiReposBar, repoPct, totalRepos > reposLimit);
                } else {
                    kpiReposVal.textContent = `${totalRepos}`;
                    kpiReposSub.textContent = 'No active repo quota';
                    setProgressBar(kpiReposBar, 0);
                }

                const kpiLocVal = document.getElementById('kpi-loc-val');
                const kpiLocSub = document.getElementById('kpi-loc-sub');
                const kpiLocBar = document.getElementById('kpi-loc-bar');

                if (locLimit === -1) {
                    kpiLocVal.textContent = formatCompactNum(totalLoc);
                    kpiLocSub.textContent = `${totalLoc.toLocaleString()} LOC (Unlimited)`;
                    setProgressBar(kpiLocBar, totalLoc > 0 ? 30 : 0);
                } else if (locLimit > 0) {
                    const locPct = Math.round(Number(data.loc_usage_percentage || 0));
                    kpiLocVal.textContent = `${formatCompactNum(totalLoc)} / ${formatCompactNum(locLimit)}`;
                    kpiLocSub.textContent = `${locPct}% of ${locLimit.toLocaleString()} LOC cap`;
                    setProgressBar(kpiLocBar, locPct, totalLoc > locLimit);
                } else {
                    kpiLocVal.textContent = totalLoc.toLocaleString();
                    kpiLocSub.textContent = 'Activate a plan to index new PRs';
                    setProgressBar(kpiLocBar, 0);
                }

                // Active Plan Overview Card
                const planCard = document.getElementById('plan-overview-card');
                const planCardPill = document.getElementById('plan-card-pill');
                const planCardIcon = document.getElementById('plan-card-icon');
                const paidTitle = document.getElementById('paid-plan-title');
                const paidDesc = document.getElementById('paid-plan-desc');
                const quickUpgradeBtn = document.getElementById('quick-upgrade-btn');
                const proUpgradeSec = document.getElementById('pro-upgrade-section');

                if (hasAccess) {
                    planCard.style.display = 'block';
                    planCard.classList.remove('dash-card--accent', 'dash-card--trial', 'dash-card--team');
                    planCardPill.className = 'dash-status-pill';

                    if (isTrial) {
                        planCard.classList.add('dash-card--trial');
                        planCardPill.classList.add('is-trial');
                        planCardPill.textContent = 'TRIALING';
                        planCardIcon.className = 'fa-solid fa-sparkles';
                        paidTitle.textContent = `${planLabel} 15-Day Free Trial`;
                        paidDesc.textContent = `You have full access to ${planLabel} features while evaluating N3MO. Upgrade before your trial ends to keep PR checks running seamlessly.`;
                    } else if (planType.startsWith('team')) {
                        planCard.classList.add('dash-card--team');
                        planCardPill.classList.add('is-team');
                        planCardPill.textContent = 'ACTIVE';
                        planCardIcon.className = 'fa-solid fa-users';
                        paidTitle.textContent = `${planLabel} Subscription Active`;
                        paidDesc.textContent = `Your team workspace supports up to ${formatLimit(reposLimit)} repositories with monorepo dependency resolution.`;
                    } else {
                        planCard.classList.add('dash-card--accent');
                        planCardPill.classList.add('is-active');
                        planCardPill.textContent = 'ACTIVE';
                        planCardIcon.className = 'fa-solid fa-shield-halved';
                        paidTitle.textContent = `${planLabel} Subscription Active`;
                        paidDesc.textContent = planType === 'enterprise'
                            ? 'Thank you for supporting N3MO! Your workspace has unlimited repositories and lines of code.'
                            : `Thank you for supporting N3MO! Your workspace supports up to ${formatLimit(reposLimit)} repositories.`;
                    }

                    document.getElementById('quota-repos-val').textContent = formatLimit(reposLimit);
                    document.getElementById('quota-per-repo-val').textContent = formatLimit(perRepoLimit, ' LOC');
                    document.getElementById('quota-total-loc-val').textContent = formatLimit(locLimit, ' LOC');

                    const nextTier = isTrial ? 'pro' : PLAN_META[planType]?.next;
                    const nextBtnText = isTrial ? 'Lock in Pro ($49/mo)' : PLAN_META[planType]?.nextLabel;
                    if (nextTier && nextBtnText) {
                        proUpgradeSec.style.display = 'flex';
                        quickUpgradeBtn.setAttribute('data-plan', nextTier);
                        quickUpgradeBtn.textContent = nextBtnText;
                        document.getElementById('rollover-hint-text').textContent = isTrial
                            ? 'Your trial includes full Pro limits while you evaluate.'
                            : 'Remaining active days roll over automatically on upgrade.';
                    } else {
                        proUpgradeSec.style.display = 'none';
                    }
                } else {
                    planCard.style.display = 'none';
                }

                // Webhook Section
                const webhookSection = document.getElementById('webhook-section');
                if (hasAccess) {
                    webhookSection.style.display = 'block';
                    payloadInput.value = `${window.location.origin}/github/webhook`;
                    secretInput.value = data.webhook_secret || '';
                } else {
                    webhookSection.style.display = 'none';
                    secretInput.value = '';
                }

                renderTrackedRepos(data.loc_stats, perRepoLimit);
                updatePlanCardsState(planType, hasAccess, isTrial);
            }

            loadingEl.style.display = 'none';
            contentEl.style.display = 'flex';

            // Handle ?plan=<tier> deep-link checkout
            const urlParams = new URLSearchParams(window.location.search);
            const requestedPlan = urlParams.get('plan');
            if (requestedPlan) {
                const targetBtn = document.querySelector(`.dash-pricing-grid .upgrade-btn[data-plan="${CSS.escape(requestedPlan)}"]`);
                if (targetBtn && !targetBtn.disabled) {
                    window.history.replaceState({}, document.title, window.location.pathname);
                    targetBtn.click();
                }
            }
        } catch (err) {
            console.error('Failed to load dashboard data:', err);
            loadingEl.style.display = 'none';
            errorMsgEl.textContent = err.message || 'Network or server error. Please try again.';
            errorEl.style.display = 'flex';
        }
    }

    if (retryBtn) {
        retryBtn.addEventListener('click', loadDashboard);
    }

    if (copyUrlBtn && payloadInput) {
        copyUrlBtn.addEventListener('click', async () => {
            const ok = await copyText(payloadInput.value, 'Webhook Payload URL copied');
            if (ok) {
                copyUrlBtn.innerHTML = '<i class="fa-solid fa-check"></i> Copied';
                setTimeout(() => {
                    copyUrlBtn.innerHTML = '<i class="fa-regular fa-copy"></i> Copy URL';
                }, 2000);
            }
        });
    }

    if (copySecretBtn && secretInput) {
        copySecretBtn.addEventListener('click', async () => {
            const ok = await copyText(secretInput.value, 'Webhook secret copied');
            if (ok) {
                copySecretBtn.innerHTML = '<i class="fa-solid fa-check"></i> Copied';
                setTimeout(() => {
                    copySecretBtn.innerHTML = '<i class="fa-regular fa-copy"></i> Copy';
                }, 2000);
            }
        });
    }

    if (toggleSecretBtn && secretInput) {
        toggleSecretBtn.addEventListener('click', () => {
            const hidden = secretInput.type === 'password';
            secretInput.type = hidden ? 'text' : 'password';
            toggleSecretBtn.innerHTML = hidden
                ? '<i class="fa-regular fa-eye-slash"></i> Hide'
                : '<i class="fa-regular fa-eye"></i> Show';
        });
    }

    if (logoutBtn) {
        logoutBtn.addEventListener('click', async () => {
            if (secretInput) {
                secretInput.type = 'password';
                secretInput.value = '';
            }
            await fetch('/api/auth/logout', { method: 'POST', credentials: 'include' });
            window.location.href = '/';
        });
    }

    // Razorpay Upgrade / Checkout Handlers
    document.querySelectorAll('.upgrade-btn').forEach((btn) => {
        btn.addEventListener('click', async (e) => {
            if (!userData || !userData.user?.github_id) return;

            const targetBtn = e.currentTarget;
            const targetPlan = targetBtn.getAttribute('data-plan') || 'pro';
            const originalHTML = targetBtn.innerHTML;

            targetBtn.innerHTML = '<i class="fa-solid fa-circle-notch fa-spin"></i> Processing...';
            targetBtn.disabled = true;

            const restoreBtn = () => {
                targetBtn.innerHTML = originalHTML;
                targetBtn.disabled = false;
            };

            try {
                if (targetPlan === 'free') {
                    const freeRes = await fetch('/api/billing/activate-free', {
                        method: 'POST',
                        credentials: 'include',
                    });
                    if (!freeRes.ok) {
                        const errData = await freeRes.json().catch(() => ({}));
                        throw new Error(errData.detail || 'Failed to activate Free plan');
                    }
                    await loadDashboard();
                    showToast('Free plan activated!');
                    restoreBtn();
                    return;
                }

                const res = await fetch('/api/billing/create-order', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    credentials: 'include',
                    body: JSON.stringify({
                        tier_id: targetPlan,
                        discount: '',
                    }),
                });

                if (!res.ok) {
                    const errData = await res.json().catch(() => ({}));
                    throw new Error(errData.detail || 'Failed to create checkout order');
                }

                const data = await res.json();
                if (!data.order_id) {
                    throw new Error('Checkout initialization failed. Please try again.');
                }

                if (typeof window.Razorpay === 'undefined') {
                    throw new Error('Razorpay checkout script was blocked (please disable adblockers and try again).');
                }

                const options = {
                    key: data.key_id,
                    name: 'N3MO',
                    description: `${PLAN_META[targetPlan]?.label || targetPlan.toUpperCase()} Subscription`,
                    order_id: data.order_id,
                    handler: async function (response) {
                        try {
                            const verifyRes = await fetch('/api/billing/verify-payment', {
                                method: 'POST',
                                headers: { 'Content-Type': 'application/json' },
                                credentials: 'include',
                                body: JSON.stringify({
                                    razorpay_payment_id: response.razorpay_payment_id,
                                    razorpay_order_id: response.razorpay_order_id,
                                    razorpay_signature: response.razorpay_signature,
                                    tier_id: targetPlan,
                                }),
                            });

                            if (verifyRes.ok) {
                                showToast(`Upgraded to ${PLAN_META[targetPlan]?.label || targetPlan.toUpperCase()}!`, 'success');
                                setTimeout(() => window.location.reload(), 900);
                            } else {
                                const errJson = await verifyRes.json().catch(() => ({}));
                                showToast(errJson.detail || 'Payment verification failed. Contact support.', 'error');
                                restoreBtn();
                            }
                        } catch {
                            showToast('Network error verifying payment.', 'error');
                            restoreBtn();
                        }
                    },
                    prefill: {
                        name: userData.user.username,
                    },
                    theme: {
                        color: '#f59e0b',
                    },
                    modal: {
                        ondismiss: restoreBtn,
                    },
                };

                const rzp = new window.Razorpay(options);
                rzp.on('payment.failed', (response) => {
                    showToast('Payment failed: ' + (response.error?.description || 'Unknown error'), 'error');
                    restoreBtn();
                });
                rzp.open();
            } catch (err) {
                console.error(err);
                showToast(err.message || 'Checkout error. Please try again.', 'error');
                restoreBtn();
            }
        });
    });

    loadDashboard();
});
