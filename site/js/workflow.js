'use strict';

const byId = id => document.getElementById(id);
const statusLabels = {
    pending: 'Awaiting retest',
    retested: 'Awaiting decision',
    published: 'Published',
    rejected: 'Rejected',
};

function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text != null) element.textContent = text;
    if (className) element.className = className;
    return element;
}

function message(id, content = '') {
    const target = byId(id);
    target.textContent = content;
    target.hidden = !content;
}

async function request(path, { token, method = 'GET', body, asFile = false } = {}) {
    const headers = {};
    if (token) headers.Authorization = `Bearer ${token}`;
    if (body && !(body instanceof FormData)) {
        headers['Content-Type'] = 'application/json';
        body = JSON.stringify(body);
    }
    let response;
    try {
        response = await fetch(`/api/${path}`, {
            headers, method, body, cache: 'no-store', redirect: 'error',
        });
    } catch {
        throw new Error('Could not reach the benchmark service. Check your connection and try again.');
    }
    if (asFile && response.ok) return response.blob();
    const data = await response.json().catch(() => null);
    if (!response.ok || !data) {
        throw new Error(data?.error || `The server could not process this request (HTTP ${response.status}).`);
    }
    return data;
}

function saveFile(blob, name) {
    const url = URL.createObjectURL(blob);
    const link = node('a');
    link.download = name;
    link.href = url;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
}

function checkUpload(input, limit) {
    const file = input.files[0];
    if (!file?.size) throw new Error('Select a non-empty file.');
    if (file.size > limit * 1024 * 1024) throw new Error(`${file.name} exceeds the ${limit} MB limit.`);
}

function benchmarkName(benchmark) {
    return [benchmark.demo ? 'Demo' : 'RTL-DebugBench', benchmark.version, `${benchmark.tasks} tasks`].join(' · ');
}

function percent(value) {
    return `${(value * 100).toFixed(2)}%`;
}

function statusBadge(status) {
    return node('span', statusLabels[status], `status-badge is-${status}`);
}

function scoreTable(record) {
    const table = node('table', null, 'score-table');
    table.append(node('caption', 'Diagnosis scores', 'sr-label'));
    const headings = table.createTHead().insertRow();
    for (const label of ['Metric', 'Initial', 'Retest']) headings.append(node('th', label));
    const body = table.createTBody();
    const metrics = [
        ['F1', 'f1'], ['Precision', 'precision'], ['Recall', 'recall'],
        ['Mean line IoU', 'mean_line_iou'], ['Type accuracy', 'type_accuracy'],
        ['Hit@1', 'hit_at_1'], ['Hit@5', 'hit_at_5'],
    ];
    for (const [label, field] of metrics) {
        const row = body.insertRow();
        const heading = node('th', label);
        heading.scope = 'row';
        row.append(heading);
        for (const score of [record.initial, record.retest]) {
            const value = score?.[field];
            row.insertCell().textContent = value == null ? '—' :
                field === 'mean_line_iou' ? value.toFixed(4) : percent(value);
        }
    }
    return table;
}

function renderSummary(parent, record) {
    const heading = node('div', null, 'summary-heading');
    heading.append(node('h2', record.agent), statusBadge(record.status));
    const identity = [record.team, record.model, record.version, `${record.initial.tasks} tasks`].join(' · ');
    const meta = `Submission ${record.id} · Updated ${new Date(record.updated_at).toLocaleString()}`;
    parent.replaceChildren(heading, node('p', identity, 'hint'), node('p', meta, 'hint'), scoreTable(record));
    if (record.retest && record.changed) {
        parent.append(node('p', 'The retest differs from the original submission.', 'notice caution'));
    }
    if (record.note && !record.history) {
        parent.append(node('h4', 'Reviewer note'), node('p', record.note, 'run-text'));
    }
    if (record.status === 'published') {
        const link = node('a', 'View leaderboard →', 'small-link');
        link.href = 'index.html';
        parent.append(link);
    }
}

function initMenu() {
    const current = location.pathname.split('/').pop() || 'index.html';
    const link = [...document.querySelectorAll('.sidebar-nav a')].find(a => a.getAttribute('href') === current);
    if (link) {
        link.classList.add('active');
        link.setAttribute('aria-current', 'page');
    }
    const menu = byId('site-sidebar');
    const overlay = document.querySelector('.sidebar-overlay');
    const opener = document.querySelector('.sidebar-opener');
    const closer = document.querySelector('.mobile-nav-toggle');
    function setOpen(open) {
        menu.classList.toggle('open', open);
        overlay.classList.toggle('active', open);
        opener.setAttribute('aria-expanded', String(open));
        (open ? closer : opener).focus();
    }
    opener.addEventListener('click', () => setOpen(true));
    closer.addEventListener('click', () => setOpen(false));
    overlay.addEventListener('click', () => setOpen(false));
    document.addEventListener('keydown', event => {
        if (event.key === 'Escape' && menu.classList.contains('open')) setOpen(false);
    });
}

initMenu();
