'use strict';

const loginForm = byId('login-form');
const retestForm = byId('retest-form');
const decisionForm = byId('decision-form');
const queueFilter = byId('queue-filter');
let token = '';
let current = null;
let records = [];
let benchmark;
let busy = false;

function setBusy(value) {
    busy = value;
    for (const control of document.querySelectorAll('.workflow button, .workflow select, .workflow input, .workflow textarea')) {
        control.disabled = value;
    }
    byId('review-panel').setAttribute('aria-busy', String(value));
}

function clearNotices() {
    message('review-error');
    message('action-error');
    message('review-success');
}

function signOut() {
    token = '';
    records = [];
    current = null;
    loginForm.reset();
    byId('admin-token').value = '';
    byId('review-panel').hidden = true;
    loginForm.hidden = false;
    byId('review-detail').hidden = true;
    byId('github-link').removeAttribute('href');
    for (const id of ['review-queue', 'review-summary', 'instructions', 'source-version']) {
        byId(id).replaceChildren();
    }
    retestForm.reset();
    decisionForm.reset();
    queueFilter.value = '';
    clearNotices();
    message('login-error');
    setBusy(false);
}

function renderQueue(selectedId) {
    const filtered = records.filter(item => !queueFilter.value || item.status === queueFilter.value);
    const queue = byId('review-queue');
    queue.replaceChildren();
    byId('queue-title').textContent = `Review queue (${filtered.length})`;
    byId('empty-queue').hidden = filtered.length > 0;
    byId('review-detail').hidden = !filtered.length;
    current = filtered.find(item => item.id === selectedId) || filtered[0] || null;
    if (!current) return;

    for (const item of filtered) {
        const button = node('button', null, 'queue-item');
        button.type = 'button';
        button.append(node('strong', item.agent), node('span', `${item.team} · ${item.model}`, 'hint'),
            node('span', `${item.id} · ${new Date(item.created_at).toLocaleString()}`, 'hint'), statusBadge(item.status));
        if (item === current) button.setAttribute('aria-current', 'true');
        button.addEventListener('click', () => {
            if (busy || current === item) return;
            clearNotices();
            queue.querySelector('[aria-current]')?.removeAttribute('aria-current');
            button.setAttribute('aria-current', 'true');
            current = item;
            renderDetail();
            if (matchMedia('(max-width: 760px)').matches) byId('review-detail').scrollIntoView();
        });
        queue.append(button);
    }
    renderDetail();
}

function renderDetail() {
    const item = current;
    renderSummary(byId('review-summary'), item);
    const repoSource = item.source_type === 'github';
    const link = byId('github-link');
    link.removeAttribute('href');
    link.hidden = !repoSource;
    byId('get-source').hidden = repoSource;
    if (repoSource) {
        const repo = new URL(item.github);
        if (repo.origin === 'https://github.com' && /^[a-f0-9]{40}$/i.test(item.commit)) {
            link.href = repo.origin + repo.pathname.replace(/\/$/, '') + '/tree/' + item.commit;
        }
    }
    byId('source-version').textContent = repoSource ? `Commit ${item.commit}` : `SHA-256 ${item.sha256}`;
    byId('instructions').textContent = item.instructions;
    retestForm.reset();
    byId('demo-retest-panel').hidden = !item.bundled_demo || item.status !== 'pending';
    byId('get-rerun').hidden = !item.retest;
    retestForm.hidden = item.status !== 'pending';
    byId('retest-hint').textContent = `(JSONL, up to ${benchmark.max_result_mb} MB)`;
    decisionForm.reset();
    const retested = item.status === 'retested';
    decisionForm.hidden = !(retested || item.status === 'pending');
    byId('publish').hidden = !retested;
    byId('decision-hint').textContent = !retested
        ? 'If the run cannot be reproduced, explain the problem before rejecting it.'
        : item.changed
            ? 'Explain the differences before publishing the retest score or rejecting the submission.'
            : 'Publish the retest score, or give a reason for rejection.';
}

async function loadQueue(authorization) {
    const [info, response] = await Promise.all([
        request('benchmark'), request('reviews', { token: authorization }),
    ]);
    benchmark = info;
    records = response.items;
    byId('review-benchmark').textContent = benchmarkName(info);
    renderQueue(current?.id);
}

loginForm.addEventListener('submit', async event => {
    event.preventDefault();
    if (busy) return;
    const entered = byId('admin-token').value.trim();
    if (!entered) return message('login-error', 'Enter the reviewer token.');
    byId('admin-token').value = '';
    message('login-error');
    setBusy(true);
    try {
        await loadQueue(entered);
        token = entered;
        loginForm.hidden = true;
        byId('review-panel').hidden = false;
    } catch (error) {
        message('login-error', error.message);
    } finally {
        setBusy(false);
    }
});

byId('refresh-queue').addEventListener('click', async () => {
    if (busy) return;
    clearNotices();
    setBusy(true);
    try {
        await loadQueue(token);
    } catch (error) {
        message('review-error', error.message);
    } finally {
        setBusy(false);
    }
});

queueFilter.addEventListener('change', () => {
    clearNotices();
    renderQueue(current?.id);
});

function reviewPath(action) {
    return `reviews/${encodeURIComponent(current.id)}/${action}`;
}

async function downloadArtifact(kind) {
    if (busy) return;
    clearNotices();
    setBusy(true);
    try {
        const file = await request(reviewPath(kind), { token, asFile: true });
        saveFile(file, { source: 'agent.zip', results: 'original-results.jsonl', rerun: 'rerun.jsonl' }[kind]);
    } catch (error) {
        message('action-error', error.message);
    } finally {
        setBusy(false);
    }
}

async function submitAction(action, body) {
    if (busy) return;
    clearNotices();
    setBusy(true);
    try {
        const updated = await request(reviewPath(action), { method: 'POST', body, token });
        records = records.map(item => item.id === updated.id ? updated : item);
        if (queueFilter.value && queueFilter.value !== updated.status) queueFilter.value = '';
        renderQueue(updated.id);
        const confirmation = {
            'demo-retest': 'Demo rerun scored. Compare both scores before publishing.',
            retest: 'Retest scored. Review both scores before publishing.',
            publish: 'The retest score is now on the leaderboard.',
            reject: 'Submission rejected.',
        };
        message('review-success', confirmation[action]);
        byId('review-success').scrollIntoView({ block: 'nearest' });
    } catch (error) {
        message('action-error', error.message);
    } finally {
        setBusy(false);
    }
}

retestForm.addEventListener('submit', event => {
    event.preventDefault();
    if (busy || current?.status !== 'pending') return;
    try {
        checkUpload(byId('retest-file'), benchmark.max_result_mb);
        submitAction('retest', new FormData(retestForm));
    } catch (error) {
        message('action-error', error.message);
    }
});

decisionForm.addEventListener('submit', event => {
    event.preventDefault();
    const action = event.submitter?.value;
    if (busy || !['publish', 'reject'].includes(action)) return;
    if (action === 'publish' && current.status !== 'retested') return;
    const note = byId('decision-note').value.trim();
    if (!note && (action === 'reject' || current.changed)) {
        message('action-error', 'Enter a decision note explaining your choice.');
        byId('decision-note').focus();
        return;
    }
    const question = action === 'publish'
        ? `Publish ${current.agent} with a retest F1 of ${percent(current.retest.f1)}?`
        : `Reject ${current.agent}’s submission?`;
    if (window.confirm(question)) submitAction(action, { note });
});

byId('demo-retest').addEventListener('click', () => submitAction('demo-retest', {}));
byId('get-rerun').addEventListener('click', () => downloadArtifact('rerun'));
byId('get-results').addEventListener('click', () => downloadArtifact('results'));
byId('get-source').addEventListener('click', () => downloadArtifact('source'));
byId('logout').addEventListener('click', signOut);
window.addEventListener('pagehide', signOut);
